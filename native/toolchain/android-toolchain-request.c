#define _GNU_SOURCE
#include "android-toolchain-request.h"

#include <ctype.h>
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

/* The driver is built only for the two packaged Android ABIs. Deriving the
 * compiled ABI from compiler macros keeps lease equality a build property:
 * there is no environment variable, argv override or test hook. */
#if defined(__aarch64__) || defined(__arm64__)
#define QFLI_REQUEST_COMPILED_ABI "arm64-v8a"
#elif defined(__x86_64__) || defined(_M_X64)
#define QFLI_REQUEST_COMPILED_ABI "x86_64"
#else
#error "qfli toolchain request utility has no compiled ABI mapping"
#endif

#define QFLI_REQUEST_MAX_ALLOC (512u * 1024u)
/* Decoded strings are not charged to the allocation budget, so a small initial
 * capacity keeps the many-tiny-keys worst case bounded. Growth is doubling and
 * capped by the per-string ceiling. */
#define QFLI_REQUEST_STRING_INITIAL 64u

struct qfli_toolchain_request_value {
    qfli_toolchain_request_value_type type;
    /* Every node is owned by the document list, so a rejected parse frees the
     * whole partially built tree without per-frame cleanup paths. */
    qfli_toolchain_request_value *next;
    union {
        bool boolean;
        /* Exact JSON number token, NUL-terminated for convenience. */
        struct {
            char *text;
            size_t length;
        } number;
        struct {
            char *bytes;
            size_t length;
        } string;
        struct {
            qfli_toolchain_request_value **items;
            size_t count;
        } array;
        struct {
            char **keys;
            size_t *key_lengths;
            qfli_toolchain_request_value **values;
            size_t count;
        } object;
    } as;
};

struct qfli_toolchain_request_json {
    qfli_toolchain_request_value *root;
    qfli_toolchain_request_value *nodes;
    size_t allocated_bytes;
    size_t node_count;
    size_t entry_count;
};

typedef struct {
    const unsigned char *bytes;
    size_t length;
    size_t offset;
    size_t depth;
    qfli_toolchain_request_json *document;
    qfli_toolchain_request_error *error;
} parser;

static void set_error(parser *p, qfli_toolchain_request_status status) {
    if (p->error != NULL) {
        p->error->status = status;
        p->error->byte_offset = p->offset;
    }
}

static bool has_bytes(const parser *p, size_t count) {
    return count <= p->length - p->offset;
}

static int peek_byte(const parser *p) {
    return p->offset < p->length ? p->bytes[p->offset] : -1;
}

static void skip_whitespace(parser *p) {
    while (p->offset < p->length) {
        const unsigned char ch = p->bytes[p->offset];
        if (ch != ' ' && ch != '\t' && ch != '\n' && ch != '\r') return;
        ++p->offset;
    }
}

static void *doc_alloc(parser *p, size_t count, size_t size) {
    if (count != 0 && size > SIZE_MAX / count) {
        set_error(p, QFLI_TOOLCHAIN_REQUEST_LIMIT_EXCEEDED);
        return NULL;
    }
    const size_t bytes = count * size;
    if (bytes > QFLI_REQUEST_MAX_ALLOC ||
        p->document->allocated_bytes > QFLI_REQUEST_MAX_ALLOC - bytes) {
        set_error(p, QFLI_TOOLCHAIN_REQUEST_LIMIT_EXCEEDED);
        return NULL;
    }
    void *result = calloc(count, size);
    if (result == NULL) {
        set_error(p, QFLI_TOOLCHAIN_REQUEST_NO_MEMORY);
        return NULL;
    }
    p->document->allocated_bytes += bytes;
    return result;
}

/* Grow an entry vector. Only the growth delta is charged to the document
 * budget, so an object or array that grows one element at a time is not billed
 * quadratically and a legal request is never rejected for accounting reasons. */
static void *doc_grow(parser *p, void *old, size_t old_count, size_t new_count,
                      size_t size) {
    if (new_count <= old_count) {
        set_error(p, QFLI_TOOLCHAIN_REQUEST_LIMIT_EXCEEDED);
        return NULL;
    }
    const size_t delta = (new_count - old_count) * size;
    if (delta > QFLI_REQUEST_MAX_ALLOC ||
        p->document->allocated_bytes > QFLI_REQUEST_MAX_ALLOC - delta) {
        set_error(p, QFLI_TOOLCHAIN_REQUEST_LIMIT_EXCEEDED);
        return NULL;
    }
    void *grown = realloc(old, new_count * size);
    if (grown == NULL) {
        set_error(p, QFLI_TOOLCHAIN_REQUEST_NO_MEMORY);
        return NULL;
    }
    p->document->allocated_bytes += delta;
    return grown;
}

/* Every value node joins the document list at allocation time. A rejected
 * parse therefore frees one list instead of walking three partially built
 * subtrees, and no error path can leak a node. */
static qfli_toolchain_request_value *value_alloc(parser *p) {
    if (++p->document->node_count > QFLI_TOOLCHAIN_REQUEST_MAX_NODES) {
        set_error(p, QFLI_TOOLCHAIN_REQUEST_LIMIT_EXCEEDED);
        return NULL;
    }
    qfli_toolchain_request_value *node = doc_alloc(p, 1, sizeof(*node));
    if (node == NULL) return NULL;
    node->next = p->document->nodes;
    p->document->nodes = node;
    return node;
}

static bool is_hex(unsigned char ch) {
    return (ch >= '0' && ch <= '9') ||
           (ch >= 'a' && ch <= 'f') ||
           (ch >= 'A' && ch <= 'F');
}

static unsigned hex_value(unsigned char ch) {
    if (ch >= '0' && ch <= '9') return (unsigned)(ch - '0');
    if (ch >= 'a' && ch <= 'f') return (unsigned)(ch - 'a' + 10);
    return (unsigned)(ch - 'A' + 10);
}

static bool decode_utf8(const unsigned char *bytes, size_t length,
                        uint32_t *codepoint, size_t *width) {
    if (length == 0) return false;
    const unsigned char first = bytes[0];
    if (first < 0x80) {
        *codepoint = first;
        *width = 1;
        return true;
    }
    size_t count;
    uint32_t value;
    uint32_t minimum;
    if (first >= 0xc2 && first <= 0xdf) {
        count = 2;
        value = first & 0x1f;
        minimum = 0x80;
    } else if (first >= 0xe0 && first <= 0xef) {
        count = 3;
        value = first & 0x0f;
        minimum = 0x800;
    } else if (first >= 0xf0 && first <= 0xf4) {
        count = 4;
        value = first & 0x07;
        minimum = 0x10000;
    } else {
        return false;
    }
    if (count > length) return false;
    for (size_t i = 1; i < count; ++i) {
        if ((bytes[i] & 0xc0) != 0x80) return false;
        value = (value << 6) | (bytes[i] & 0x3f);
    }
    if (value < minimum || value > 0x10ffff ||
        (value >= 0xd800 && value <= 0xdfff)) return false;
    *codepoint = value;
    *width = count;
    return true;
}

typedef struct {
    unsigned char *bytes;
    size_t length;
    size_t capacity;
} byte_buffer;

/* Growable decoded-string buffer. Growth is bounded by the per-string ceiling,
 * which equals the whole request ceiling: raw UTF-8 never expands and every
 * escape shrinks, so no request can produce a longer decoded string. */
static qfli_toolchain_request_status buffer_reserve(byte_buffer *buffer, parser *p,
                                                    size_t needed) {
    if (needed <= buffer->capacity) return QFLI_TOOLCHAIN_REQUEST_OK;
    size_t capacity = buffer->capacity == 0 ? QFLI_REQUEST_STRING_INITIAL
                                            : buffer->capacity;
    while (capacity < needed) {
        if (capacity > QFLI_TOOLCHAIN_REQUEST_MAX_STRING_BYTES / 2u) {
            capacity = QFLI_TOOLCHAIN_REQUEST_MAX_STRING_BYTES;
            break;
        }
        capacity *= 2u;
    }
    if (capacity < needed) {
        set_error(p, QFLI_TOOLCHAIN_REQUEST_LIMIT_EXCEEDED);
        return QFLI_TOOLCHAIN_REQUEST_LIMIT_EXCEEDED;
    }
    unsigned char *grown = realloc(buffer->bytes, capacity);
    if (grown == NULL) {
        set_error(p, QFLI_TOOLCHAIN_REQUEST_NO_MEMORY);
        return QFLI_TOOLCHAIN_REQUEST_NO_MEMORY;
    }
    buffer->bytes = grown;
    buffer->capacity = capacity;
    return QFLI_TOOLCHAIN_REQUEST_OK;
}

static qfli_toolchain_request_status buffer_append(byte_buffer *buffer, parser *p,
                                                   const unsigned char *bytes,
                                                   size_t count) {
    if (count == 0) return QFLI_TOOLCHAIN_REQUEST_OK;
    if (count > QFLI_TOOLCHAIN_REQUEST_MAX_STRING_BYTES - buffer->length) {
        set_error(p, QFLI_TOOLCHAIN_REQUEST_LIMIT_EXCEEDED);
        return QFLI_TOOLCHAIN_REQUEST_LIMIT_EXCEEDED;
    }
    const qfli_toolchain_request_status status =
        buffer_reserve(buffer, p, buffer->length + count);
    if (status != QFLI_TOOLCHAIN_REQUEST_OK) return status;
    memcpy(buffer->bytes + buffer->length, bytes, count);
    buffer->length += count;
    return QFLI_TOOLCHAIN_REQUEST_OK;
}

static qfli_toolchain_request_status buffer_append_byte(byte_buffer *buffer,
                                                        parser *p,
                                                        unsigned char byte) {
    return buffer_append(buffer, p, &byte, 1u);
}

static qfli_toolchain_request_status buffer_append_codepoint(byte_buffer *buffer,
                                                             parser *p,
                                                             uint32_t codepoint) {
    unsigned char encoded[4];
    size_t count;
    if (codepoint == 0) {
        /* Escaped U+0000 is valid JSON and must not fail syntax. Semantic
         * validation rejects it in entry, argv and root paths after accepted;
         * correlation rejects it in protocol, sessionId and lease values. */
        encoded[0] = 0x00;
        return buffer_append(buffer, p, encoded, 1u);
    }
    if (codepoint <= 0x7f) {
        encoded[0] = (unsigned char)codepoint;
        count = 1u;
    } else if (codepoint <= 0x7ff) {
        encoded[0] = (unsigned char)(0xc0 | (codepoint >> 6));
        encoded[1] = (unsigned char)(0x80 | (codepoint & 0x3f));
        count = 2u;
    } else if (codepoint <= 0xffff) {
        encoded[0] = (unsigned char)(0xe0 | (codepoint >> 12));
        encoded[1] = (unsigned char)(0x80 | ((codepoint >> 6) & 0x3f));
        encoded[2] = (unsigned char)(0x80 | (codepoint & 0x3f));
        count = 3u;
    } else {
        encoded[0] = (unsigned char)(0xf0 | (codepoint >> 18));
        encoded[1] = (unsigned char)(0x80 | ((codepoint >> 12) & 0x3f));
        encoded[2] = (unsigned char)(0x80 | ((codepoint >> 6) & 0x3f));
        encoded[3] = (unsigned char)(0x80 | (codepoint & 0x3f));
        count = 4u;
    }
    return buffer_append(buffer, p, encoded, count);
}

/* Finish a decoded scalar and append the NUL terminator. The terminator sits
 * one byte past the decoded ceiling and is never counted as string content. */
static qfli_toolchain_request_status buffer_finish(byte_buffer *buffer, parser *p) {
    if (buffer->length + 1u > buffer->capacity) {
        size_t capacity = buffer->capacity == 0 ? QFLI_REQUEST_STRING_INITIAL
                                                : buffer->capacity;
        while (capacity < buffer->length + 1u) {
            if (capacity > QFLI_TOOLCHAIN_REQUEST_MAX_STRING_BYTES / 2u) {
                capacity = QFLI_TOOLCHAIN_REQUEST_MAX_STRING_BYTES + 1u;
                break;
            }
            capacity *= 2u;
        }
        unsigned char *grown = realloc(buffer->bytes, capacity);
        if (grown == NULL) {
            set_error(p, QFLI_TOOLCHAIN_REQUEST_NO_MEMORY);
            return QFLI_TOOLCHAIN_REQUEST_NO_MEMORY;
        }
        buffer->bytes = grown;
        buffer->capacity = capacity;
    }
    buffer->bytes[buffer->length] = '\0';
    return QFLI_TOOLCHAIN_REQUEST_OK;
}

static qfli_toolchain_request_status parse_string(parser *p, char **result,
                                                    size_t *result_length) {
    if (peek_byte(p) != '"') {
        set_error(p, QFLI_TOOLCHAIN_REQUEST_INVALID_SYNTAX);
        return QFLI_TOOLCHAIN_REQUEST_INVALID_SYNTAX;
    }
    ++p->offset;
    byte_buffer buffer = {0};
    qfli_toolchain_request_status status = QFLI_TOOLCHAIN_REQUEST_OK;
    while (p->offset < p->length) {
        const size_t scalar_start = p->offset;
        const unsigned char ch = p->bytes[p->offset++];
        if (ch == '"') {
            status = buffer_finish(&buffer, p);
            if (status != QFLI_TOOLCHAIN_REQUEST_OK) break;
            *result = (char *)buffer.bytes;
            *result_length = buffer.length;
            return QFLI_TOOLCHAIN_REQUEST_OK;
        }
        if (ch < 0x20) {
            set_error(p, QFLI_TOOLCHAIN_REQUEST_INVALID_SYNTAX);
            status = QFLI_TOOLCHAIN_REQUEST_INVALID_SYNTAX;
            break;
        }
        if (ch == '\\') {
            if (p->offset >= p->length) {
                set_error(p, QFLI_TOOLCHAIN_REQUEST_INVALID_SYNTAX);
                status = QFLI_TOOLCHAIN_REQUEST_INVALID_SYNTAX;
                break;
            }
            const unsigned char escape = p->bytes[p->offset++];
            unsigned char plain = 0;
            switch (escape) {
                case '"': plain = '"'; break;
                case '\\': plain = '\\'; break;
                case '/': plain = '/'; break;
                case 'b': plain = '\b'; break;
                case 'f': plain = '\f'; break;
                case 'n': plain = '\n'; break;
                case 'r': plain = '\r'; break;
                case 't': plain = '\t'; break;
                case 'u': {
                    if (!has_bytes(p, 4) || !is_hex(p->bytes[p->offset]) ||
                        !is_hex(p->bytes[p->offset + 1]) ||
                        !is_hex(p->bytes[p->offset + 2]) ||
                        !is_hex(p->bytes[p->offset + 3])) {
                        set_error(p, QFLI_TOOLCHAIN_REQUEST_INVALID_SYNTAX);
                        status = QFLI_TOOLCHAIN_REQUEST_INVALID_SYNTAX;
                        break;
                    }
                    uint32_t codepoint = (hex_value(p->bytes[p->offset]) << 12) |
                                         (hex_value(p->bytes[p->offset + 1]) << 8) |
                                         (hex_value(p->bytes[p->offset + 2]) << 4) |
                                         hex_value(p->bytes[p->offset + 3]);
                    p->offset += 4;
                    if (codepoint >= 0xd800 && codepoint <= 0xdbff) {
                        if (!has_bytes(p, 6) || p->bytes[p->offset] != '\\' ||
                            p->bytes[p->offset + 1] != 'u' ||
                            !is_hex(p->bytes[p->offset + 2]) ||
                            !is_hex(p->bytes[p->offset + 3]) ||
                            !is_hex(p->bytes[p->offset + 4]) ||
                            !is_hex(p->bytes[p->offset + 5])) {
                            set_error(p, QFLI_TOOLCHAIN_REQUEST_INVALID_UTF8);
                            status = QFLI_TOOLCHAIN_REQUEST_INVALID_UTF8;
                            break;
                        }
                        const uint32_t low =
                            (hex_value(p->bytes[p->offset + 2]) << 12) |
                            (hex_value(p->bytes[p->offset + 3]) << 8) |
                            (hex_value(p->bytes[p->offset + 4]) << 4) |
                            hex_value(p->bytes[p->offset + 5]);
                        if (low < 0xdc00 || low > 0xdfff) {
                            set_error(p, QFLI_TOOLCHAIN_REQUEST_INVALID_UTF8);
                            status = QFLI_TOOLCHAIN_REQUEST_INVALID_UTF8;
                            break;
                        }
                        p->offset += 6;
                        codepoint = 0x10000u + ((codepoint - 0xd800u) << 10) +
                                    (low - 0xdc00u);
                    } else if (codepoint >= 0xdc00 && codepoint <= 0xdfff) {
                        set_error(p, QFLI_TOOLCHAIN_REQUEST_INVALID_UTF8);
                        status = QFLI_TOOLCHAIN_REQUEST_INVALID_UTF8;
                        break;
                    }
                    /* U+0000 decodes to a real NUL byte in the value. It is
                     * legal JSON; the field class decides whether it is a
                     * preaccept or post-accept rejection. */
                    status = buffer_append_codepoint(&buffer, p, codepoint);
                    continue;
                }
                default:
                    set_error(p, QFLI_TOOLCHAIN_REQUEST_INVALID_SYNTAX);
                    status = QFLI_TOOLCHAIN_REQUEST_INVALID_SYNTAX;
                    break;
            }
            if (status != QFLI_TOOLCHAIN_REQUEST_OK) break;
            status = buffer_append_byte(&buffer, p, plain);
            if (status != QFLI_TOOLCHAIN_REQUEST_OK) break;
            continue;
        }
        if (ch < 0x80) {
            status = buffer_append_byte(&buffer, p, ch);
            if (status != QFLI_TOOLCHAIN_REQUEST_OK) break;
            continue;
        }
        /* Copy the whole scalar from the source in original byte order; the
         * decoded string is byte-identical to the validated input. */
        uint32_t codepoint;
        size_t width;
        if (!decode_utf8(p->bytes + scalar_start, p->length - scalar_start,
                         &codepoint, &width)) {
            set_error(p, QFLI_TOOLCHAIN_REQUEST_INVALID_UTF8);
            status = QFLI_TOOLCHAIN_REQUEST_INVALID_UTF8;
            break;
        }
        p->offset = scalar_start + width;
        status = buffer_append(&buffer, p, p->bytes + scalar_start, width);
        if (status != QFLI_TOOLCHAIN_REQUEST_OK) break;
    }
    if (status == QFLI_TOOLCHAIN_REQUEST_OK) {
        set_error(p, QFLI_TOOLCHAIN_REQUEST_INVALID_SYNTAX);
        status = QFLI_TOOLCHAIN_REQUEST_INVALID_SYNTAX;
    }
    free(buffer.bytes);
    return status;
}

static qfli_toolchain_request_status parse_value(parser *p,
                                                   qfli_toolchain_request_value **result);

static qfli_toolchain_request_status parse_number(parser *p,
                                                    qfli_toolchain_request_value **result) {
    const size_t start = p->offset;
    bool well_formed = true;
    if (peek_byte(p) == '-') ++p->offset;
    if (peek_byte(p) == '0') {
        ++p->offset;
        /* A leading zero may not be followed by another digit. */
        if (isdigit((unsigned char)peek_byte(p))) well_formed = false;
    } else if (peek_byte(p) >= '1' && peek_byte(p) <= '9') {
        while (isdigit((unsigned char)peek_byte(p))) ++p->offset;
    } else {
        well_formed = false;
    }
    /* Fraction: '.' plus at least one digit. */
    if (well_formed && peek_byte(p) == '.') {
        ++p->offset;
        if (!isdigit((unsigned char)peek_byte(p))) {
            well_formed = false;
        } else {
            while (isdigit((unsigned char)peek_byte(p))) ++p->offset;
        }
    }
    /* Exponent: 'e'/'E', optional sign, at least one digit. */
    if (well_formed && (peek_byte(p) == 'e' || peek_byte(p) == 'E')) {
        ++p->offset;
        if (peek_byte(p) == '+' || peek_byte(p) == '-') ++p->offset;
        if (!isdigit((unsigned char)peek_byte(p))) {
            well_formed = false;
        } else {
            while (isdigit((unsigned char)peek_byte(p))) ++p->offset;
        }
    }
    if (!well_formed) {
        p->offset = start;
        set_error(p, QFLI_TOOLCHAIN_REQUEST_INVALID_SYNTAX);
        return QFLI_TOOLCHAIN_REQUEST_INVALID_SYNTAX;
    }
    /* The exact token is retained. Fraction and exponent tokens are not
     * rounded, truncated or reformatted; integer suitability is a later
     * semantic decision. */
    const size_t length = p->offset - start;
    qfli_toolchain_request_value *node = value_alloc(p);
    if (node == NULL) return p->error->status;
    char *text = doc_alloc(p, length + 1u, 1u);
    if (text == NULL) return p->error->status;
    memcpy(text, p->bytes + start, length);
    text[length] = '\0';
    node->type = QFLI_TOOLCHAIN_REQUEST_NUMBER;
    node->as.number.text = text;
    node->as.number.length = length;
    *result = node;
    return QFLI_TOOLCHAIN_REQUEST_OK;
}

static qfli_toolchain_request_status parse_array(parser *p,
                                                   qfli_toolchain_request_value **result) {
    ++p->offset;
    qfli_toolchain_request_value *node = value_alloc(p);
    if (node == NULL) return p->error->status;
    node->type = QFLI_TOOLCHAIN_REQUEST_ARRAY;
    if (++p->depth > QFLI_TOOLCHAIN_REQUEST_MAX_DEPTH) {
        set_error(p, QFLI_TOOLCHAIN_REQUEST_LIMIT_EXCEEDED);
        return QFLI_TOOLCHAIN_REQUEST_LIMIT_EXCEEDED;
    }
    skip_whitespace(p);
    while (peek_byte(p) != ']') {
        if (p->offset >= p->length) {
            set_error(p, QFLI_TOOLCHAIN_REQUEST_INVALID_SYNTAX);
            return QFLI_TOOLCHAIN_REQUEST_INVALID_SYNTAX;
        }
        qfli_toolchain_request_value *item_value = NULL;
        qfli_toolchain_request_status status = parse_value(p, &item_value);
        if (status != QFLI_TOOLCHAIN_REQUEST_OK) return status;
        const size_t count = node->as.array.count;
        if (count >= QFLI_TOOLCHAIN_REQUEST_MAX_ENTRIES) {
            set_error(p, QFLI_TOOLCHAIN_REQUEST_LIMIT_EXCEEDED);
            return QFLI_TOOLCHAIN_REQUEST_LIMIT_EXCEEDED;
        }
        qfli_toolchain_request_value **items = doc_grow(
            p, node->as.array.items, count, count + 1u, sizeof(*items));
        if (items == NULL) return p->error->status;
        node->as.array.items = items;
        node->as.array.items[count] = item_value;
        node->as.array.count = count + 1u;
        if (++p->document->entry_count > QFLI_TOOLCHAIN_REQUEST_MAX_ENTRIES) {
            set_error(p, QFLI_TOOLCHAIN_REQUEST_LIMIT_EXCEEDED);
            return QFLI_TOOLCHAIN_REQUEST_LIMIT_EXCEEDED;
        }
        skip_whitespace(p);
        if (peek_byte(p) == ',') {
            ++p->offset;
            skip_whitespace(p);
            if (peek_byte(p) == ']') {
                set_error(p, QFLI_TOOLCHAIN_REQUEST_INVALID_SYNTAX);
                return QFLI_TOOLCHAIN_REQUEST_INVALID_SYNTAX;
            }
            continue;
        }
        if (peek_byte(p) != ']') {
            set_error(p, QFLI_TOOLCHAIN_REQUEST_INVALID_SYNTAX);
            return QFLI_TOOLCHAIN_REQUEST_INVALID_SYNTAX;
        }
    }
    ++p->offset;
    --p->depth;
    *result = node;
    return QFLI_TOOLCHAIN_REQUEST_OK;
}

/* Duplicate detection is length-aware: a decoded key may contain U+0000, so
 * comparison must never stop at the first NUL byte. */
static bool key_exists(const qfli_toolchain_request_value *object,
                       const char *key, size_t length) {
    for (size_t i = 0; i < object->as.object.count; ++i) {
        if (object->as.object.key_lengths[i] == length &&
            memcmp(object->as.object.keys[i], key, length) == 0) return true;
    }
    return false;
}

static qfli_toolchain_request_status parse_object(parser *p,
                                                    qfli_toolchain_request_value **result) {
    ++p->offset;
    qfli_toolchain_request_value *node = value_alloc(p);
    if (node == NULL) return p->error->status;
    node->type = QFLI_TOOLCHAIN_REQUEST_OBJECT;
    if (++p->depth > QFLI_TOOLCHAIN_REQUEST_MAX_DEPTH) {
        set_error(p, QFLI_TOOLCHAIN_REQUEST_LIMIT_EXCEEDED);
        return QFLI_TOOLCHAIN_REQUEST_LIMIT_EXCEEDED;
    }
    skip_whitespace(p);
    while (peek_byte(p) != '}') {
        if (p->offset >= p->length || peek_byte(p) != '"') {
            set_error(p, QFLI_TOOLCHAIN_REQUEST_INVALID_SYNTAX);
            return QFLI_TOOLCHAIN_REQUEST_INVALID_SYNTAX;
        }
        char *key = NULL;
        size_t key_length = 0;
        qfli_toolchain_request_status status = parse_string(p, &key, &key_length);
        if (status != QFLI_TOOLCHAIN_REQUEST_OK) return status;
        if (key_exists(node, key, key_length)) {
            free(key);
            set_error(p, QFLI_TOOLCHAIN_REQUEST_DUPLICATE_KEY);
            return QFLI_TOOLCHAIN_REQUEST_DUPLICATE_KEY;
        }
        skip_whitespace(p);
        if (peek_byte(p) != ':') {
            free(key);
            set_error(p, QFLI_TOOLCHAIN_REQUEST_INVALID_SYNTAX);
            return QFLI_TOOLCHAIN_REQUEST_INVALID_SYNTAX;
        }
        ++p->offset;
        skip_whitespace(p);
        qfli_toolchain_request_value *value = NULL;
        status = parse_value(p, &value);
        if (status != QFLI_TOOLCHAIN_REQUEST_OK) {
            free(key);
            return status;
        }
        const size_t count = node->as.object.count;
        if (count >= QFLI_TOOLCHAIN_REQUEST_MAX_ENTRIES) {
            free(key);
            set_error(p, QFLI_TOOLCHAIN_REQUEST_LIMIT_EXCEEDED);
            return QFLI_TOOLCHAIN_REQUEST_LIMIT_EXCEEDED;
        }
        char **keys = doc_grow(p, node->as.object.keys, count, count + 1u,
                               sizeof(*keys));
        if (keys == NULL) {
            free(key);
            return p->error->status;
        }
        node->as.object.keys = keys;
        size_t *lengths = doc_grow(p, node->as.object.key_lengths, count,
                                   count + 1u, sizeof(*lengths));
        if (lengths == NULL) {
            free(key);
            return p->error->status;
        }
        node->as.object.key_lengths = lengths;
        qfli_toolchain_request_value **values = doc_grow(
            p, node->as.object.values, count, count + 1u, sizeof(*values));
        if (values == NULL) {
            free(key);
            return p->error->status;
        }
        node->as.object.values = values;
        keys[count] = key;
        lengths[count] = key_length;
        values[count] = value;
        node->as.object.count = count + 1u;
        if (++p->document->entry_count > QFLI_TOOLCHAIN_REQUEST_MAX_ENTRIES) {
            set_error(p, QFLI_TOOLCHAIN_REQUEST_LIMIT_EXCEEDED);
            return QFLI_TOOLCHAIN_REQUEST_LIMIT_EXCEEDED;
        }
        skip_whitespace(p);
        if (peek_byte(p) == ',') {
            ++p->offset;
            skip_whitespace(p);
            if (peek_byte(p) == '}') {
                set_error(p, QFLI_TOOLCHAIN_REQUEST_INVALID_SYNTAX);
                return QFLI_TOOLCHAIN_REQUEST_INVALID_SYNTAX;
            }
            continue;
        }
        if (peek_byte(p) != '}') {
            set_error(p, QFLI_TOOLCHAIN_REQUEST_INVALID_SYNTAX);
            return QFLI_TOOLCHAIN_REQUEST_INVALID_SYNTAX;
        }
    }
    ++p->offset;
    --p->depth;
    *result = node;
    return QFLI_TOOLCHAIN_REQUEST_OK;
}

static qfli_toolchain_request_status parse_value(parser *p,
                                                   qfli_toolchain_request_value **result) {
    skip_whitespace(p);
    const int ch = peek_byte(p);
    if (ch == '"') {
        char *text = NULL;
        size_t length = 0;
        qfli_toolchain_request_status status = parse_string(p, &text, &length);
        if (status != QFLI_TOOLCHAIN_REQUEST_OK) return status;
        qfli_toolchain_request_value *node = value_alloc(p);
        if (node == NULL) { free(text); return p->error->status; }
        node->type = QFLI_TOOLCHAIN_REQUEST_STRING;
        node->as.string.bytes = text;
        node->as.string.length = length;
        *result = node;
        return QFLI_TOOLCHAIN_REQUEST_OK;
    }
    if (ch == '{') return parse_object(p, result);
    if (ch == '[') return parse_array(p, result);
    if (ch == '-' || (ch >= '0' && ch <= '9')) return parse_number(p, result);
    if (ch == 't' && has_bytes(p, 4) && memcmp(p->bytes + p->offset, "true", 4) == 0) {
        p->offset += 4;
        qfli_toolchain_request_value *node = value_alloc(p);
        if (node == NULL) return p->error->status;
        node->type = QFLI_TOOLCHAIN_REQUEST_BOOLEAN;
        node->as.boolean = true;
        *result = node;
        return QFLI_TOOLCHAIN_REQUEST_OK;
    }
    if (ch == 'f' && has_bytes(p, 5) && memcmp(p->bytes + p->offset, "false", 5) == 0) {
        p->offset += 5;
        qfli_toolchain_request_value *node = value_alloc(p);
        if (node == NULL) return p->error->status;
        node->type = QFLI_TOOLCHAIN_REQUEST_BOOLEAN;
        node->as.boolean = false;
        *result = node;
        return QFLI_TOOLCHAIN_REQUEST_OK;
    }
    if (ch == 'n' && has_bytes(p, 4) && memcmp(p->bytes + p->offset, "null", 4) == 0) {
        p->offset += 4;
        qfli_toolchain_request_value *node = value_alloc(p);
        if (node == NULL) return p->error->status;
        node->type = QFLI_TOOLCHAIN_REQUEST_NULL;
        *result = node;
        return QFLI_TOOLCHAIN_REQUEST_OK;
    }
    set_error(p, QFLI_TOOLCHAIN_REQUEST_INVALID_SYNTAX);
    return QFLI_TOOLCHAIN_REQUEST_INVALID_SYNTAX;
}

/* Destroy walks the document node list, not the value tree, because a rejected
 * parse may have left an object or array only partly linked. */
static void free_document_values(qfli_toolchain_request_json *json) {
    qfli_toolchain_request_value *node = json->nodes;
    while (node != NULL) {
        qfli_toolchain_request_value *next = node->next;
        if (node->type == QFLI_TOOLCHAIN_REQUEST_NUMBER) {
            free(node->as.number.text);
        } else if (node->type == QFLI_TOOLCHAIN_REQUEST_STRING) {
            free(node->as.string.bytes);
        } else if (node->type == QFLI_TOOLCHAIN_REQUEST_ARRAY) {
            free(node->as.array.items);
        } else if (node->type == QFLI_TOOLCHAIN_REQUEST_OBJECT) {
            for (size_t i = 0; i < node->as.object.count; ++i) {
                free(node->as.object.keys[i]);
            }
            free(node->as.object.keys);
            free(node->as.object.key_lengths);
            free(node->as.object.values);
        }
        free(node);
        node = next;
    }
    json->nodes = NULL;
    json->root = NULL;
}

static const qfli_toolchain_request_value *object_get(
    const qfli_toolchain_request_value *object, const char *key) {
    if (object == NULL || object->type != QFLI_TOOLCHAIN_REQUEST_OBJECT) return NULL;
    const size_t length = strlen(key);
    for (size_t i = 0; i < object->as.object.count; ++i) {
        if (object->as.object.key_lengths[i] == length &&
            memcmp(object->as.object.keys[i], key, length) == 0) {
            return object->as.object.values[i];
        }
    }
    return NULL;
}

static bool object_has_only(const qfli_toolchain_request_value *object,
                            const char *const *keys, size_t count) {
    if (object == NULL || object->type != QFLI_TOOLCHAIN_REQUEST_OBJECT) return false;
    for (size_t i = 0; i < object->as.object.count; ++i) {
        bool found = false;
        for (size_t j = 0; j < count; ++j) {
            if (object->as.object.key_lengths[i] == strlen(keys[j]) &&
                memcmp(object->as.object.keys[i], keys[j],
                       object->as.object.key_lengths[i]) == 0) {
                found = true;
                break;
            }
        }
        if (!found) return false;
    }
    return true;
}

static bool is_lower_hex(const char *text, size_t length) {
    if (length == 0) return false;
    for (size_t i = 0; i < length; ++i) {
        if (!((text[i] >= '0' && text[i] <= '9') ||
              (text[i] >= 'a' && text[i] <= 'f'))) return false;
    }
    return true;
}

static bool is_token(const char *text, size_t length, size_t maximum) {
    if (length == 0 || length > maximum ||
        !(text[0] >= 'a' && text[0] <= 'z')) return false;
    for (size_t i = 1; i < length; ++i) {
        const char ch = text[i];
        if (!((ch >= 'a' && ch <= 'z') || (ch >= '0' && ch <= '9') ||
              ch == '+' || ch == '.' || ch == '_' || ch == '-')) return false;
    }
    return true;
}

static bool valid_path_text(const char *text, size_t length, bool absolute,
                            size_t maximum) {
    if (length == 0 || length > maximum || (absolute && text[0] != '/') ||
        (!absolute && (text[0] == '/' || text[0] == '\\')) ||
        text[length - 1] == '/' || text[length - 1] == '\\') return false;
    /* A zero-length, `.` or `..` component is rejected in any position. A
     * bare "/" root is rejected here too because it names no confined
     * directory; every accepted root has at least one real component. */
    size_t component_start = absolute ? 1u : 0u;
    for (size_t i = component_start; i <= length; ++i) {
        if (i != length && text[i] != '/') {
            if ((unsigned char)text[i] < 0x20 || (unsigned char)text[i] == 0x7f ||
                text[i] == '\\') return false;
            continue;
        }
        const size_t component_length = i - component_start;
        const bool dot_segment = component_length == 1u &&
                                 text[component_start] == '.';
        const bool dotdot_segment = component_length == 2u &&
                                    text[component_start] == '.' &&
                                    text[component_start + 1u] == '.';
        if (component_length == 0 || dot_segment || dotdot_segment) return false;
        component_start = i + 1u;
    }
    return true;
}

/* Amendment 5: the complete decoded ASCII package name is 3..223 bytes.
 * Require at least two dot-separated, letter-leading segments; remaining
 * segment characters are ASCII letters, digits or underscore. No catalog or
 * installed-package identity check belongs to this preaccept syntax stage. */
static bool valid_package_name(const char *text, size_t length) {
    if (length < 3u || length > 223u) return false;
    size_t segments = 0;
    size_t index = 0;
    while (index < length) {
        const char first = text[index];
        if (!((first >= 'a' && first <= 'z') || (first >= 'A' && first <= 'Z'))) {
            return false;
        }
        ++index;
        while (index < length && text[index] != '.') {
            const char ch = text[index];
            if (!((ch >= 'a' && ch <= 'z') || (ch >= 'A' && ch <= 'Z') ||
                  (ch >= '0' && ch <= '9') || ch == '_')) return false;
            ++index;
        }
        ++segments;
        if (index < length) {
            ++index; /* consume '.'; the next iteration requires a letter */
            if (index == length) return false;
        }
    }
    return segments >= 2u;
}

/* Canonical positive int64 decimal string: ^[1-9][0-9]{0,18}$ and at most
 * 9223372036854775807. Zero, sign, whitespace, point and exponent are invalid. */
static bool valid_long_version_code(const char *text, size_t length) {
    if (length == 0 || length > 19u || text[0] < '1' || text[0] > '9') return false;
    for (size_t i = 1; i < length; ++i) {
        if (text[i] < '0' || text[i] > '9') return false;
    }
    static const char maximum[] = "9223372036854775807";
    if (length != 19u) return true;
    return memcmp(text, maximum, 19u) <= 0;
}

/* Phase 1. Everything here must hold before `accepted`: the closed top-level
 * key set, the exact protocol literal, the canonical sessionId, the closed
 * lease with its syntax-checked values, and the argv resource ceilings in
 * design section 4.2 that bound allocation. Semantic field values stay
 * unjudged. */
static qfli_toolchain_request_status correlate_request(
    qfli_toolchain_request_document *document,
    qfli_toolchain_request_error *error) {
    static const char *const top_keys[] = {
        "protocol", "sessionId", "action", "language", "projectRoot", "entry",
        "outputDir", "assetsRoot", "timeoutMs", "stdinPresent", "argv", "lease",
        "options"
    };
    static const char *const lease_keys[] = {
        "packageName", "longVersionCode", "abi", "manifestSha256"
    };
    const qfli_toolchain_request_value *root = document->json->root;
    if (root == NULL || root->type != QFLI_TOOLCHAIN_REQUEST_OBJECT) {
        if (error != NULL) error->status = QFLI_TOOLCHAIN_REQUEST_INVALID_ENVELOPE;
        return QFLI_TOOLCHAIN_REQUEST_INVALID_ENVELOPE;
    }
    if (!object_has_only(root, top_keys, sizeof(top_keys) / sizeof(top_keys[0]))) {
        if (error != NULL) error->status = QFLI_TOOLCHAIN_REQUEST_UNKNOWN_KEY;
        return QFLI_TOOLCHAIN_REQUEST_UNKNOWN_KEY;
    }
    size_t length = 0;
    const char *protocol = qfli_toolchain_request_string(
        object_get(root, "protocol"), &length);
    if (protocol == NULL || length != strlen("qfli-toolchain/1") ||
        memchr(protocol, 0, length) != NULL ||
        memcmp(protocol, "qfli-toolchain/1", length) != 0) {
        if (error != NULL) error->status = QFLI_TOOLCHAIN_REQUEST_INVALID_ENVELOPE;
        return QFLI_TOOLCHAIN_REQUEST_INVALID_ENVELOPE;
    }
    const char *session_id = qfli_toolchain_request_string(
        object_get(root, "sessionId"), &length);
    if (session_id == NULL || length != 32u ||
        memchr(session_id, 0, length) != NULL ||
        !is_lower_hex(session_id, length)) {
        if (error != NULL) error->status = QFLI_TOOLCHAIN_REQUEST_INVALID_TOKEN;
        return QFLI_TOOLCHAIN_REQUEST_INVALID_TOKEN;
    }
    const qfli_toolchain_request_value *lease = object_get(root, "lease");
    if (lease == NULL || lease->type != QFLI_TOOLCHAIN_REQUEST_OBJECT ||
        !object_has_only(lease, lease_keys, sizeof(lease_keys) / sizeof(lease_keys[0]))) {
        if (error != NULL) error->status = QFLI_TOOLCHAIN_REQUEST_INVALID_LEASE;
        return QFLI_TOOLCHAIN_REQUEST_INVALID_LEASE;
    }
    const char *package_text = qfli_toolchain_request_string(
        object_get(lease, "packageName"), &length);
    if (package_text == NULL || memchr(package_text, 0, length) != NULL ||
        !valid_package_name(package_text, length)) {
        if (error != NULL) error->status = QFLI_TOOLCHAIN_REQUEST_INVALID_LEASE;
        return QFLI_TOOLCHAIN_REQUEST_INVALID_LEASE;
    }
    const char *version_text = qfli_toolchain_request_string(
        object_get(lease, "longVersionCode"), &length);
    if (version_text == NULL || memchr(version_text, 0, length) != NULL ||
        !valid_long_version_code(version_text, length)) {
        if (error != NULL) error->status = QFLI_TOOLCHAIN_REQUEST_INVALID_LEASE;
        return QFLI_TOOLCHAIN_REQUEST_INVALID_LEASE;
    }
    const char *abi_text = qfli_toolchain_request_string(
        object_get(lease, "abi"), &length);
    if (abi_text == NULL || memchr(abi_text, 0, length) != NULL ||
        !((length == strlen("arm64-v8a") && memcmp(abi_text, "arm64-v8a", length) == 0) ||
          (length == strlen("x86_64") && memcmp(abi_text, "x86_64", length) == 0))) {
        if (error != NULL) error->status = QFLI_TOOLCHAIN_REQUEST_INVALID_LEASE;
        return QFLI_TOOLCHAIN_REQUEST_INVALID_LEASE;
    }
    /* Amendment 3: the leased ABI must equal the ABI this translation unit was
     * compiled for. A supported-but-different ABI is an invalid lease, so it
     * rejects before `accepted` with no external lease source or new key. */
    const char *compiled_abi = qfli_toolchain_request_compiled_abi();
    const size_t compiled_length = strlen(compiled_abi);
    if (length != compiled_length || memcmp(abi_text, compiled_abi, length) != 0) {
        if (error != NULL) error->status = QFLI_TOOLCHAIN_REQUEST_INVALID_LEASE;
        return QFLI_TOOLCHAIN_REQUEST_INVALID_LEASE;
    }
    const char *manifest_text = qfli_toolchain_request_string(
        object_get(lease, "manifestSha256"), &length);
    if (manifest_text == NULL || length != 64u ||
        memchr(manifest_text, 0, length) != NULL ||
        !is_lower_hex(manifest_text, length)) {
        if (error != NULL) error->status = QFLI_TOOLCHAIN_REQUEST_INVALID_LEASE;
        return QFLI_TOOLCHAIN_REQUEST_INVALID_LEASE;
    }
    /* Resource ceilings on argv are semantic, not correlation, checks. The
     * frozen event grammar makes every other request field a post-accept
     * decision, and the AST is already bounded by the 64 KiB request, the node
     * ceiling and the entry ceiling below. Nothing is allocated here. */
    document->request.protocol = protocol;
    document->request.session_id = session_id;
    document->request.package_name = package_text;
    document->request.long_version_code = version_text;
    document->request.abi = abi_text;
    document->request.manifest_sha256 = manifest_text;
    document->request.lease = lease;
    document->request.root = root;
    return QFLI_TOOLCHAIN_REQUEST_OK;
}

#define REQUEST_REJECT(token)                          \
    do {                                               \
        if (error != NULL) error->status = (token);    \
        return QFLI_TOOLCHAIN_REQUEST_SEMANTICS_BAD_REQUEST; \
    } while (0)

qfli_toolchain_request_semantics qfli_toolchain_request_validate(
    qfli_toolchain_request_document *document,
    qfli_toolchain_request_error *error) {
    if (error != NULL) { error->status = QFLI_TOOLCHAIN_REQUEST_OK; error->byte_offset = 0; }
    if (document == NULL || document->json == NULL ||
        document->json->root == NULL || document->request.root == NULL ||
        document->request.session_id == NULL) {
        if (error != NULL) error->status = QFLI_TOOLCHAIN_REQUEST_INVALID_ARGUMENT;
        return QFLI_TOOLCHAIN_REQUEST_SEMANTICS_INTERNAL;
    }
    const qfli_toolchain_request_value *root = document->json->root;
    size_t length = 0;
    const char *action = qfli_toolchain_request_string(
        object_get(root, "action"), &length);
    if (action == NULL) REQUEST_REJECT(QFLI_TOOLCHAIN_REQUEST_WRONG_TYPE);
    if (!is_token(action, length, 64u)) REQUEST_REJECT(QFLI_TOOLCHAIN_REQUEST_INVALID_TOKEN);
    const char *language = qfli_toolchain_request_string(
        object_get(root, "language"), &length);
    if (language == NULL) REQUEST_REJECT(QFLI_TOOLCHAIN_REQUEST_WRONG_TYPE);
    if (!is_token(language, length, 64u)) REQUEST_REJECT(QFLI_TOOLCHAIN_REQUEST_INVALID_TOKEN);
    const char *project_root = qfli_toolchain_request_string(
        object_get(root, "projectRoot"), &length);
    if (project_root == NULL) REQUEST_REJECT(QFLI_TOOLCHAIN_REQUEST_WRONG_TYPE);
    /* An escaped NUL is valid JSON but not a path string. Length-aware check:
     * strlen would stop at the NUL and miss trailing bytes. */
    if (memchr(project_root, 0, length) != NULL) {
        REQUEST_REJECT(QFLI_TOOLCHAIN_REQUEST_INVALID_PATH);
    }
    if (!valid_path_text(project_root, length, true,
                         QFLI_TOOLCHAIN_REQUEST_MAX_PATH_BYTES)) {
        REQUEST_REJECT(QFLI_TOOLCHAIN_REQUEST_INVALID_PATH);
    }
    const char *entry = qfli_toolchain_request_string(
        object_get(root, "entry"), &length);
    if (entry == NULL) REQUEST_REJECT(QFLI_TOOLCHAIN_REQUEST_WRONG_TYPE);
    if (memchr(entry, 0, length) != NULL) {
        REQUEST_REJECT(QFLI_TOOLCHAIN_REQUEST_INVALID_PATH);
    }
    if (!valid_path_text(entry, length, false,
                         QFLI_TOOLCHAIN_REQUEST_MAX_ENTRY_BYTES)) {
        REQUEST_REJECT(QFLI_TOOLCHAIN_REQUEST_INVALID_PATH);
    }
    /* A colon is always rejected: no drive prefix and no alternate data path. */
    if (memchr(entry, ':', length) != NULL) {
        REQUEST_REJECT(QFLI_TOOLCHAIN_REQUEST_INVALID_PATH);
    }
    const char *output_dir = qfli_toolchain_request_string(
        object_get(root, "outputDir"), &length);
    if (output_dir == NULL) REQUEST_REJECT(QFLI_TOOLCHAIN_REQUEST_WRONG_TYPE);
    if (memchr(output_dir, 0, length) != NULL) {
        REQUEST_REJECT(QFLI_TOOLCHAIN_REQUEST_INVALID_PATH);
    }
    if (!valid_path_text(output_dir, length, true,
                         QFLI_TOOLCHAIN_REQUEST_MAX_PATH_BYTES)) {
        REQUEST_REJECT(QFLI_TOOLCHAIN_REQUEST_INVALID_PATH);
    }
    const char *assets_root = qfli_toolchain_request_string(
        object_get(root, "assetsRoot"), &length);
    if (assets_root == NULL) REQUEST_REJECT(QFLI_TOOLCHAIN_REQUEST_WRONG_TYPE);
    if (memchr(assets_root, 0, length) != NULL) {
        REQUEST_REJECT(QFLI_TOOLCHAIN_REQUEST_INVALID_PATH);
    }
    if (!valid_path_text(assets_root, length, true,
                         QFLI_TOOLCHAIN_REQUEST_MAX_PATH_BYTES)) {
        REQUEST_REJECT(QFLI_TOOLCHAIN_REQUEST_INVALID_PATH);
    }
    const qfli_toolchain_request_value *timeout = object_get(root, "timeoutMs");
    /* Integer-only field: a valid JSON fraction or exponent token is a
     * semantic bad_request here, not a syntax failure. An integer token
     * outside int64 or outside 1000..120000 is also bad_request. Detail comes
     * from qfli_toolchain_request_number_kind_of. */
    int64_t timeout_ms = 0;
    const qfli_toolchain_request_number_kind kind =
        qfli_toolchain_request_number_kind_of(timeout);
    if (kind == QFLI_TOOLCHAIN_REQUEST_NUMBER_NONE) {
        REQUEST_REJECT(QFLI_TOOLCHAIN_REQUEST_WRONG_TYPE);
    }
    if (kind == QFLI_TOOLCHAIN_REQUEST_NUMBER_NON_INTEGER) {
        REQUEST_REJECT(QFLI_TOOLCHAIN_REQUEST_NON_INTEGER);
    }
    if (kind == QFLI_TOOLCHAIN_REQUEST_NUMBER_OUT_OF_RANGE ||
        !qfli_toolchain_request_integer_i64(timeout, &timeout_ms) ||
        timeout_ms < 1000 || timeout_ms > 120000) {
        REQUEST_REJECT(QFLI_TOOLCHAIN_REQUEST_INTEGER_RANGE);
    }
    const qfli_toolchain_request_value *stdin_present = object_get(root, "stdinPresent");
    bool stdin_value = false;
    if (stdin_present == NULL) REQUEST_REJECT(QFLI_TOOLCHAIN_REQUEST_WRONG_TYPE);
    if (!qfli_toolchain_request_boolean(stdin_present, &stdin_value)) {
        REQUEST_REJECT(QFLI_TOOLCHAIN_REQUEST_WRONG_TYPE);
    }
    const qfli_toolchain_request_value *argv = object_get(root, "argv");
    if (argv == NULL) REQUEST_REJECT(QFLI_TOOLCHAIN_REQUEST_WRONG_TYPE);
    if (argv->type != QFLI_TOOLCHAIN_REQUEST_ARRAY) {
        REQUEST_REJECT(QFLI_TOOLCHAIN_REQUEST_WRONG_TYPE);
    }
    const size_t argc = qfli_toolchain_request_array_size(argv);
    if (argc > QFLI_TOOLCHAIN_REQUEST_MAX_ARGC) {
        REQUEST_REJECT(QFLI_TOOLCHAIN_REQUEST_LIMIT_EXCEEDED);
    }
    /* Every element is checked before the storage allocation below, so no
     * oversized argument array is ever copied. */
    size_t argv_bytes = 0;
    for (size_t i = 0; i < argc; ++i) {
        size_t arg_length = 0;
        const char *arg = qfli_toolchain_request_string(
            qfli_toolchain_request_array_at(argv, i), &arg_length);
        if (arg == NULL) REQUEST_REJECT(QFLI_TOOLCHAIN_REQUEST_WRONG_TYPE);
        if (memchr(arg, 0, arg_length) != NULL) {
            REQUEST_REJECT(QFLI_TOOLCHAIN_REQUEST_INVALID_TOKEN);
        }
        if (arg_length > QFLI_TOOLCHAIN_REQUEST_MAX_ARG_STRING_BYTES ||
            argv_bytes > QFLI_TOOLCHAIN_REQUEST_MAX_ARG_BYTES - arg_length) {
            REQUEST_REJECT(QFLI_TOOLCHAIN_REQUEST_LIMIT_EXCEEDED);
        }
        argv_bytes += arg_length;
    }
    char **argv_storage = calloc(argc + 1u, sizeof(*argv_storage));
    if (argv_storage == NULL) {
        if (error != NULL) error->status = QFLI_TOOLCHAIN_REQUEST_NO_MEMORY;
        return QFLI_TOOLCHAIN_REQUEST_SEMANTICS_INTERNAL;
    }
    for (size_t i = 0; i < argc; ++i) {
        size_t arg_length = 0;
        argv_storage[i] = (char *)qfli_toolchain_request_string(
            qfli_toolchain_request_array_at(argv, i), &arg_length);
    }
    /* Options is absent or an empty object. Any nonempty object is a
     * correlated bad_request: no action may add arbitrary options here before
     * a reviewed schema amendment. */
    const qfli_toolchain_request_value *options = object_get(root, "options");
    if (options != NULL) {
        if (options->type != QFLI_TOOLCHAIN_REQUEST_OBJECT) {
            free(argv_storage);
            REQUEST_REJECT(QFLI_TOOLCHAIN_REQUEST_WRONG_TYPE);
        }
        if (options->as.object.count != 0) {
            free(argv_storage);
            REQUEST_REJECT(QFLI_TOOLCHAIN_REQUEST_UNKNOWN_KEY);
        }
    }
    /* Replace any argv view from a previous validate call; correlation no
     * longer allocates one. */
    free(document->argv_storage);
    document->argv_storage = argv_storage;
    document->request.action = action;
    document->request.language = language;
    document->request.project_root = project_root;
    document->request.entry = entry;
    document->request.output_dir = output_dir;
    document->request.assets_root = assets_root;
    document->request.timeout_ms = timeout_ms;
    document->request.stdin_present = stdin_value;
    document->request.argv = (const char *const *)argv_storage;
    document->request.argc = argc;
    document->request.argv_bytes = argv_bytes;
    document->request.options = options;
    document->semantics_validated = true;
    return QFLI_TOOLCHAIN_REQUEST_SEMANTICS_OK;
}

qfli_toolchain_request_status qfli_toolchain_request_parse(
    const unsigned char *bytes, size_t length,
    qfli_toolchain_request_document *document,
    qfli_toolchain_request_error *error) {
    /* The public signature keeps error optional, but the parser reports a
     * failed allocation through p->error->status without a NULL check on that
     * member. Bind one always-initialized sink here and use it for every
     * rejection path in this function, so parser state never holds NULL and no
     * allocation failure can dereference one. */
    qfli_toolchain_request_error fallback = {QFLI_TOOLCHAIN_REQUEST_OK, 0};
    qfli_toolchain_request_error *report = error != NULL ? error : &fallback;
    report->status = QFLI_TOOLCHAIN_REQUEST_OK;
    report->byte_offset = 0;
    if (document == NULL) {
        report->status = QFLI_TOOLCHAIN_REQUEST_INVALID_ARGUMENT;
        return QFLI_TOOLCHAIN_REQUEST_INVALID_ARGUMENT;
    }
    /* Zero before anything can fail, so a rejected call leaves a document that
     * qfli_toolchain_request_destroy can always accept. */
    memset(document, 0, sizeof(*document));
    if (bytes == NULL || length > QFLI_TOOLCHAIN_REQUEST_MAX_BYTES) {
        report->status = QFLI_TOOLCHAIN_REQUEST_INVALID_ARGUMENT;
        return QFLI_TOOLCHAIN_REQUEST_INVALID_ARGUMENT;
    }
    document->json = calloc(1, sizeof(*document->json));
    if (document->json == NULL) {
        report->status = QFLI_TOOLCHAIN_REQUEST_NO_MEMORY;
        return QFLI_TOOLCHAIN_REQUEST_NO_MEMORY;
    }
    parser state = {bytes, length, 0, 0, document->json, report};
    skip_whitespace(&state);
    qfli_toolchain_request_status status = parse_value(&state, &document->json->root);
    if (status == QFLI_TOOLCHAIN_REQUEST_OK) {
        skip_whitespace(&state);
        if (state.offset != state.length) {
            set_error(&state, QFLI_TOOLCHAIN_REQUEST_INVALID_SYNTAX);
            status = QFLI_TOOLCHAIN_REQUEST_INVALID_SYNTAX;
        }
    }
    if (status == QFLI_TOOLCHAIN_REQUEST_OK) status = correlate_request(document, report);
    if (status != QFLI_TOOLCHAIN_REQUEST_OK) qfli_toolchain_request_destroy(document);
    return status;
}

/* Open the request file without following any link, including in ancestors.
 * Every ancestor directory is opened with O_PATH|O_DIRECTORY|O_NOFOLLOW, which
 * needs only search permission, so Android's /data and /data/user succeed
 * without read or list permission. The final component is opened with
 * O_NOFOLLOW and, on platforms that support it, O_NONBLOCK so a FIFO is
 * rejected instead of blocking. Returns the descriptor and its fstat, or -1
 * with *failure set. */
static int open_confined_request(const char *path, struct stat *status,
                                 qfli_toolchain_request_status *failure) {
#if defined(O_PATH) && defined(O_DIRECTORY) && defined(O_NOFOLLOW)
#ifdef O_CLOEXEC
    const int cloexec = O_CLOEXEC;
#else
    const int cloexec = 0;
#endif
    int directory = open("/", O_PATH | O_DIRECTORY | O_NOFOLLOW | cloexec);
    if (directory < 0) {
        *failure = QFLI_TOOLCHAIN_REQUEST_OPEN_FAILED;
        return -1;
    }
    size_t offset = 1u; /* skip the leading '/' */
    for (;;) {
        size_t end = offset;
        while (path[end] != '\0' && path[end] != '/') ++end;
        const size_t component_length = end - offset;
        if (component_length == 0) {
            close(directory);
            *failure = QFLI_TOOLCHAIN_REQUEST_INVALID_ARGUMENT;
            return -1;
        }
        /* valid_path_text already rejected . and .. ; this guard keeps the
         * traversal from depending on that caller-side check alone. */
        if ((component_length == 1u && path[offset] == '.') ||
            (component_length == 2u && path[offset] == '.' &&
             path[offset + 1u] == '.')) {
            close(directory);
            *failure = QFLI_TOOLCHAIN_REQUEST_INVALID_ARGUMENT;
            return -1;
        }
        char component[QFLI_TOOLCHAIN_REQUEST_MAX_PATH_BYTES + 1u];
        memcpy(component, path + offset, component_length);
        component[component_length] = '\0';
        const bool last = path[end] == '\0';
        if (last) {
            int flags = O_RDONLY | O_NOFOLLOW | cloexec;
#ifdef O_NONBLOCK
            flags |= O_NONBLOCK;
#endif
            const int file = openat(directory, component, flags);
            close(directory);
            if (file < 0) {
                *failure = QFLI_TOOLCHAIN_REQUEST_OPEN_FAILED;
                return -1;
            }
            if (fstat(file, status) != 0) {
                close(file);
                *failure = QFLI_TOOLCHAIN_REQUEST_OPEN_FAILED;
                return -1;
            }
            return file;
        }
        const int next = openat(directory, component,
                                O_PATH | O_DIRECTORY | O_NOFOLLOW | cloexec);
        close(directory);
        if (next < 0) {
            *failure = QFLI_TOOLCHAIN_REQUEST_OPEN_FAILED;
            return -1;
        }
        directory = next;
        offset = end + 1u;
    }
#else
    /* Without O_PATH ancestor traversal this utility fails closed rather than
     * falling back to a path open that could follow a link in an ancestor. */
    (void)path;
    (void)status;
    *failure = QFLI_TOOLCHAIN_REQUEST_OPEN_FAILED;
    return -1;
#endif
}

qfli_toolchain_request_status qfli_toolchain_request_read_owned_file(
    const char *path, qfli_toolchain_request_document *document,
    qfli_toolchain_request_error *error) {
    if (document != NULL) memset(document, 0, sizeof(*document));
    if (path == NULL || document == NULL || path[0] != '/' ||
        !valid_path_text(path, strlen(path), true,
                         QFLI_TOOLCHAIN_REQUEST_MAX_PATH_BYTES)) {
        if (error != NULL) { error->status = QFLI_TOOLCHAIN_REQUEST_INVALID_ARGUMENT; error->byte_offset = 0; }
        return QFLI_TOOLCHAIN_REQUEST_INVALID_ARGUMENT;
    }
    struct stat before;
    qfli_toolchain_request_status failure = QFLI_TOOLCHAIN_REQUEST_OPEN_FAILED;
    const int fd = open_confined_request(path, &before, &failure);
    if (fd < 0) {
        if (error != NULL) { error->status = failure; error->byte_offset = 0; }
        return failure;
    }
    if (!S_ISREG(before.st_mode)) {
        close(fd);
        if (error != NULL) { error->status = QFLI_TOOLCHAIN_REQUEST_NOT_REGULAR; error->byte_offset = 0; }
        return QFLI_TOOLCHAIN_REQUEST_NOT_REGULAR;
    }
    if (before.st_uid != geteuid() || (before.st_mode & 07777) != 0600) {
        close(fd);
        if (error != NULL) { error->status = QFLI_TOOLCHAIN_REQUEST_WRONG_OWNER; error->byte_offset = 0; }
        return QFLI_TOOLCHAIN_REQUEST_WRONG_OWNER;
    }
#ifdef O_NONBLOCK
    /* A regular file has no blocking-open semantics; clear the flag so the
     * later read is an ordinary blocking pread/read on the same descriptor. */
    const int current = fcntl(fd, F_GETFL);
    if (current < 0 || fcntl(fd, F_SETFL, current & ~O_NONBLOCK) < 0) {
        close(fd);
        if (error != NULL) { error->status = QFLI_TOOLCHAIN_REQUEST_OPEN_FAILED; error->byte_offset = 0; }
        return QFLI_TOOLCHAIN_REQUEST_OPEN_FAILED;
    }
#endif
    if (before.st_size < 0 || (uintmax_t)before.st_size > QFLI_TOOLCHAIN_REQUEST_MAX_BYTES) {
        close(fd);
        if (error != NULL) { error->status = QFLI_TOOLCHAIN_REQUEST_TOO_LARGE; error->byte_offset = 0; }
        return QFLI_TOOLCHAIN_REQUEST_TOO_LARGE;
    }
    const size_t length = (size_t)before.st_size;
    unsigned char *bytes = malloc(length == 0 ? 1u : length);
    if (bytes == NULL) {
        close(fd);
        if (error != NULL) { error->status = QFLI_TOOLCHAIN_REQUEST_NO_MEMORY; error->byte_offset = 0; }
        return QFLI_TOOLCHAIN_REQUEST_NO_MEMORY;
    }
    size_t read_bytes = 0;
    while (read_bytes < length) {
        const ssize_t count = read(fd, bytes + read_bytes, length - read_bytes);
        if (count < 0 && errno == EINTR) continue;
        if (count <= 0) {
            free(bytes);
            close(fd);
            if (error != NULL) { error->status = QFLI_TOOLCHAIN_REQUEST_READ_FAILED; error->byte_offset = read_bytes; }
            return QFLI_TOOLCHAIN_REQUEST_READ_FAILED;
        }
        read_bytes += (size_t)count;
    }
    struct stat after;
    const bool stable = fstat(fd, &after) == 0 && after.st_dev == before.st_dev &&
                        after.st_ino == before.st_ino && after.st_size == before.st_size;
    close(fd);
    if (!stable) {
        free(bytes);
        if (error != NULL) { error->status = QFLI_TOOLCHAIN_REQUEST_READ_FAILED; error->byte_offset = 0; }
        return QFLI_TOOLCHAIN_REQUEST_READ_FAILED;
    }
    const qfli_toolchain_request_status status =
        qfli_toolchain_request_parse(bytes, length, document, error);
    free(bytes);
    return status;
}

void qfli_toolchain_request_destroy(qfli_toolchain_request_document *document) {
    if (document == NULL) return;
    if (document->json != NULL) {
        free_document_values(document->json);
        free(document->json);
    }
    free(document->argv_storage);
    memset(document, 0, sizeof(*document));
}

qfli_toolchain_request_value_type qfli_toolchain_request_value_kind(
    const qfli_toolchain_request_value *value) {
    return value == NULL ? QFLI_TOOLCHAIN_REQUEST_NULL : value->type;
}

const qfli_toolchain_request_value *qfli_toolchain_request_object_get(
    const qfli_toolchain_request_value *object, const char *key) {
    return object_get(object, key);
}

size_t qfli_toolchain_request_array_size(
    const qfli_toolchain_request_value *array) {
    return array != NULL && array->type == QFLI_TOOLCHAIN_REQUEST_ARRAY
               ? array->as.array.count : 0;
}

const qfli_toolchain_request_value *qfli_toolchain_request_array_at(
    const qfli_toolchain_request_value *array, size_t index) {
    if (array == NULL || array->type != QFLI_TOOLCHAIN_REQUEST_ARRAY ||
        index >= array->as.array.count) return NULL;
    return array->as.array.items[index];
}

const char *qfli_toolchain_request_string(
    const qfli_toolchain_request_value *value, size_t *length) {
    if (value == NULL || value->type != QFLI_TOOLCHAIN_REQUEST_STRING) return NULL;
    if (length != NULL) *length = value->as.string.length;
    return value->as.string.bytes;
}

const char *qfli_toolchain_request_compiled_abi(void) {
    return QFLI_REQUEST_COMPILED_ABI;
}

bool qfli_toolchain_request_boolean(
    const qfli_toolchain_request_value *value, bool *result) {
    if (value == NULL || value->type != QFLI_TOOLCHAIN_REQUEST_BOOLEAN || result == NULL) return false;
    *result = value->as.boolean;
    return true;
}

const char *qfli_toolchain_request_number(
    const qfli_toolchain_request_value *value, size_t *length) {
    if (value == NULL || value->type != QFLI_TOOLCHAIN_REQUEST_NUMBER) return NULL;
    if (length != NULL) *length = value->as.number.length;
    return value->as.number.text;
}

/* Decides integer suitability from the stored lexical token. A token is
 * integer-form when it has no fraction and no exponent; every other valid
 * JSON number token is NON_INTEGER. Integer-form tokens are then range-checked
 * against int64 without any intermediate overflow. */
qfli_toolchain_request_number_kind qfli_toolchain_request_number_kind_of(
    const qfli_toolchain_request_value *value) {
    if (value == NULL || value->type != QFLI_TOOLCHAIN_REQUEST_NUMBER) {
        return QFLI_TOOLCHAIN_REQUEST_NUMBER_NONE;
    }
    const char *text = value->as.number.text;
    const size_t length = value->as.number.length;
    if (memchr(text, '.', length) != NULL || memchr(text, 'e', length) != NULL ||
        memchr(text, 'E', length) != NULL) {
        return QFLI_TOOLCHAIN_REQUEST_NUMBER_NON_INTEGER;
    }
    size_t index = 0;
    const bool negative = text[0] == '-';
    if (negative) index = 1u;
    /* -0 is integer-form and numerically zero; JSON permits it. */
    uint64_t magnitude = 0;
    const uint64_t limit = negative ? (uint64_t)INT64_MAX + 1u : (uint64_t)INT64_MAX;
    for (; index < length; ++index) {
        const unsigned digit = (unsigned)(text[index] - '0');
        if (digit > 9u) return QFLI_TOOLCHAIN_REQUEST_NUMBER_OUT_OF_RANGE;
        if (magnitude > (limit - digit) / 10u) {
            return QFLI_TOOLCHAIN_REQUEST_NUMBER_OUT_OF_RANGE;
        }
        magnitude = magnitude * 10u + digit;
    }
    return QFLI_TOOLCHAIN_REQUEST_NUMBER_INTEGER;
}

bool qfli_toolchain_request_integer_i64(
    const qfli_toolchain_request_value *value, int64_t *result) {
    if (value == NULL || value->type != QFLI_TOOLCHAIN_REQUEST_NUMBER || result == NULL) return false;
    if (qfli_toolchain_request_number_kind_of(value) != QFLI_TOOLCHAIN_REQUEST_NUMBER_INTEGER) {
        return false;
    }
    const char *text = value->as.number.text;
    const size_t length = value->as.number.length;
    size_t index = 0;
    const bool negative = text[0] == '-';
    if (negative) index = 1u;
    uint64_t magnitude = 0;
    const uint64_t limit = negative ? (uint64_t)INT64_MAX + 1u : (uint64_t)INT64_MAX;
    for (; index < length; ++index) {
        const unsigned digit = (unsigned)(text[index] - '0');
        if (magnitude > (limit - digit) / 10u) return false;
        magnitude = magnitude * 10u + digit;
    }
    if (!negative) {
        *result = (int64_t)magnitude;
    } else if (magnitude == (uint64_t)INT64_MAX + 1u) {
        *result = INT64_MIN;
    } else {
        *result = -(int64_t)magnitude;
    }
    return true;
}
