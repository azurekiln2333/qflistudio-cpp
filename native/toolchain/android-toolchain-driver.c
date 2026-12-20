#define _GNU_SOURCE
#include "android-toolchain-driver-private.h"
#include "android-toolchain-events.h"

#include <dlfcn.h>
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <poll.h>
#include <signal.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/prctl.h>
#include <sys/stat.h>
#include <sys/types.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

#if defined(QFLI_DRIVER_HOST_TEST) && defined(__ANDROID__)
#error "QFLI_DRIVER_HOST_TEST is forbidden for Android production builds"
#endif

extern char **environ;

#define DRIVER_READ_BYTES 8192u
#define DRIVER_DRAIN_READS 4u
#define DRIVER_POLL_MS 100
#define DRIVER_TERM_GRACE_MS 250
#define DRIVER_KILL_GRACE_MS 1000
#define DRIVER_MAX_CHILDREN 4096u
#define DRIVER_TREE_DEPTH 64u
#define DRIVER_WORK_NAME ".qfli-toolchain-"
#define DRIVER_OBJECT_NAME "program.o"
#define DRIVER_PENDING_NAME "program.pending.so"
#define DRIVER_FINAL_NAME "program.so"

static const unsigned char k_preaccept_error[] =
    "QFLI toolchain: invalid request\n";
static const unsigned char k_replacement[] = {0xefu, 0xbfu, 0xbdu};
static volatile sig_atomic_t g_cancel_requested;

static bool decode_utf8(const unsigned char *bytes, size_t length,
                        uint32_t *codepoint, size_t *width, bool *incomplete) {
    if (incomplete != NULL) *incomplete = false;
    if (length == 0) return false;
    const unsigned char first = bytes[0];
    if (first < 0x80u) { *codepoint = first; *width = 1u; return true; }
    size_t count;
    uint32_t value;
    uint32_t minimum;
    if (first >= 0xc2u && first <= 0xdfu) { count = 2u; value = first & 0x1fu; minimum = 0x80u; }
    else if (first >= 0xe0u && first <= 0xefu) { count = 3u; value = first & 0x0fu; minimum = 0x800u; }
    else if (first >= 0xf0u && first <= 0xf4u) { count = 4u; value = first & 0x07u; minimum = 0x10000u; }
    else return false;
    for (size_t i = 1u; i < count; ++i) {
        if (i >= length) {
            if (incomplete != NULL) *incomplete = true;
            *width = count;
            return false;
        }
        if ((bytes[i] & 0xc0u) != 0x80u) return false;
        value = (value << 6u) | (bytes[i] & 0x3fu);
    }
    if (value < minimum || value > 0x10ffffu ||
        (value >= 0xd800u && value <= 0xdfffu)) return false;
    *codepoint = value;
    *width = count;
    return true;
}

typedef struct {
    char native_directory[QFLI_DRIVER_PATH_CAPACITY];
    char compiler[QFLI_DRIVER_PATH_CAPACITY];
    char linker[QFLI_DRIVER_PATH_CAPACITY];
    char executor[QFLI_DRIVER_PATH_CAPACITY];
    char runtime[QFLI_DRIVER_PATH_CAPACITY];
    char sysroot[QFLI_DRIVER_PATH_CAPACITY];
    char resources[QFLI_DRIVER_PATH_CAPACITY];
    char target[64];
} qfli_driver_toolchain;

typedef struct {
    qfli_toolchain_event_writer *writer;
    qfli_toolchain_utf8_stream streams[2];
    uint64_t retained_bytes;
    bool truncated;
    bool transport_failed;
} qfli_driver_capture;

typedef enum {
    QFLI_CHILD_EXITED,
    QFLI_CHILD_TIMED_OUT,
    QFLI_CHILD_CANCELLED,
    QFLI_CHILD_ORPHANED,
    QFLI_CHILD_TRANSPORT_FAILED,
    QFLI_CHILD_CLEANUP_FAILED,
    QFLI_CHILD_SETUP_FAILED
} qfli_child_result_kind;

typedef struct {
    qfli_child_result_kind kind;
    int exit_code;
    bool signaled;
    int signal_number;
} qfli_child_result;

typedef struct {
    unsigned char *bytes;
    size_t length;
    size_t capacity;
    bool too_large;
} qfli_driver_input;

typedef struct {
    int project_fd;
    int output_fd;
    int assets_fd;
    int native_fd;
    int work_fd;
    int output_parent_fd;
    char work_name[64];
    char work_path[QFLI_DRIVER_PATH_CAPACITY];
} qfli_driver_workspace;

static void request_cancel(int signal_number) {
    (void)signal_number;
    g_cancel_requested = 1;
}

static bool write_bytes(int fd, const unsigned char *bytes, size_t length) {
    size_t offset = 0;
    while (offset < length) {
        const ssize_t count = write(fd, bytes + offset, length - offset);
        if (count < 0 && errno == EINTR) continue;
        if (count <= 0) return false;
        offset += (size_t)count;
    }
    return true;
}

static int process_exit_code(int status) {
    if (WIFEXITED(status)) return WEXITSTATUS(status);
    if (WIFSIGNALED(status)) {
        const int code = 128 + WTERMSIG(status);
        return code > 255 ? 255 : code;
    }
    return 125;
}

static bool monotonic_now(struct timespec *value) {
    return clock_gettime(CLOCK_MONOTONIC, value) == 0;
}

static int64_t milliseconds_until(const struct timespec *deadline) {
    struct timespec now;
    if (!monotonic_now(&now)) return 0;
    int64_t milliseconds = (int64_t)(deadline->tv_sec - now.tv_sec) * 1000;
    milliseconds += (deadline->tv_nsec - now.tv_nsec) / 1000000;
    if (milliseconds < 0) return 0;
    return milliseconds;
}

static bool make_deadline(int64_t milliseconds, struct timespec *deadline) {
    if (!monotonic_now(deadline)) return false;
    deadline->tv_sec += (time_t)(milliseconds / 1000);
    deadline->tv_nsec += (long)(milliseconds % 1000) * 1000000L;
    if (deadline->tv_nsec >= 1000000000L) {
        deadline->tv_sec += 1;
        deadline->tv_nsec -= 1000000000L;
    }
    return true;
}

static qfli_child_result_kind operation_fence(const struct timespec *deadline) {
    if (g_cancel_requested) return QFLI_CHILD_CANCELLED;
    if (milliseconds_until(deadline) == 0) return QFLI_CHILD_TIMED_OUT;
    return QFLI_CHILD_EXITED;
}

static bool install_signal_handlers(void) {
    struct sigaction action;
    memset(&action, 0, sizeof(action));
    action.sa_handler = request_cancel;
    sigemptyset(&action.sa_mask);
    if (sigaction(SIGTERM, &action, NULL) != 0 ||
        sigaction(SIGINT, &action, NULL) != 0) return false;
    action.sa_handler = SIG_IGN;
    return sigaction(SIGPIPE, &action, NULL) == 0;
}

static void restore_child_signals(void) {
    struct sigaction action;
    memset(&action, 0, sizeof(action));
    action.sa_handler = SIG_DFL;
    sigemptyset(&action.sa_mask);
    (void)sigaction(SIGTERM, &action, NULL);
    (void)sigaction(SIGINT, &action, NULL);
    (void)sigaction(SIGPIPE, &action, NULL);
}

static bool enable_parent_death_signal(pid_t expected_parent) {
    if (expected_parent <= 1 ||
        prctl(PR_SET_PDEATHSIG, SIGKILL) != 0) return false;
    return getppid() == expected_parent;
}

static bool path_from_self(char *directory, size_t capacity) {
    char executable[QFLI_DRIVER_PATH_CAPACITY];
    const ssize_t length = readlink("/proc/self/exe", executable, sizeof(executable) - 1u);
    if (length <= 0 || (size_t)length >= sizeof(executable) - 1u) return false;
    executable[length] = '\0';
    char *slash = strrchr(executable, '/');
    if (slash == NULL || strcmp(slash + 1, "libqfli_toolchain.so") != 0) return false;
    *slash = '\0';
    const size_t directory_length = strlen(executable);
    if (directory_length == 0 || directory_length >= capacity) return false;
    memcpy(directory, executable, directory_length + 1u);
    return true;
}

static bool request_path(const char *root, const char *relative,
                         char *output, size_t capacity) {
    return qfli_driver_join(output, capacity, root, relative);
}

static bool open_regular_relative(int root, const char *relative) {
    const int fd = qfli_driver_open_relative(root, relative, O_RDONLY);
    if (fd < 0) return false;
    struct stat status;
    const bool valid = fstat(fd, &status) == 0 && S_ISREG(status.st_mode);
    close(fd);
    return valid;
}

static bool check_directory(int fd, uid_t owner, bool private_output) {
    struct stat status;
    if (fd < 0 || fstat(fd, &status) != 0 || !S_ISDIR(status.st_mode) ||
        status.st_uid != owner) return false;
    if (private_output && (status.st_mode & 0777u) != 0700u) return false;
    return true;
}

static bool directory_is_ancestor(int ancestor, int descendant) {
    struct stat expected;
    if (fstat(ancestor, &expected) != 0 || !S_ISDIR(expected.st_mode)) return false;
    int current = fcntl(descendant, F_DUPFD_CLOEXEC, 3);
    if (current < 0) return false;
    bool result = false;
    for (size_t depth = 0; depth < QFLI_TOOLCHAIN_REQUEST_MAX_PATH_BYTES; ++depth) {
        struct stat status;
        if (fstat(current, &status) != 0 || !S_ISDIR(status.st_mode)) break;
        if (status.st_dev == expected.st_dev && status.st_ino == expected.st_ino) {
            result = true;
            break;
        }
        const int parent = openat(current, "..", O_PATH | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC);
        if (parent < 0) break;
        struct stat parent_status;
        if (fstat(parent, &parent_status) != 0 ||
            (parent_status.st_dev == status.st_dev && parent_status.st_ino == status.st_ino)) {
            close(parent);
            break;
        }
        close(current);
        current = parent;
    }
    close(current);
    return result;
}

static bool disjoint_directories(int left, int right) {
    return !directory_is_ancestor(left, right) &&
           !directory_is_ancestor(right, left);
}

static bool open_toolchain(const qfli_toolchain_request *request,
                           qfli_driver_toolchain *toolchain,
                           int *native_fd, int *assets_fd) {
    const char *abi = request->abi;
    const char *triple = strcmp(abi, "arm64-v8a") == 0
        ? "aarch64-linux-android" : "x86_64-linux-android";
    memset(toolchain, 0, sizeof(*toolchain));
    if (!path_from_self(toolchain->native_directory,
                        sizeof(toolchain->native_directory)) ||
        !request_path(toolchain->native_directory, QFLI_DRIVER_CLANG,
                      toolchain->compiler, sizeof(toolchain->compiler)) ||
        !request_path(toolchain->native_directory, QFLI_DRIVER_LLD,
                      toolchain->linker, sizeof(toolchain->linker)) ||
        !request_path(toolchain->native_directory, "libqfli_executor.so",
                      toolchain->executor, sizeof(toolchain->executor)) ||
        !request_path(toolchain->native_directory, "libc++_shared.so",
                      toolchain->runtime, sizeof(toolchain->runtime)) ||
        !request_path(request->assets_root, "sysroot", toolchain->sysroot,
                      sizeof(toolchain->sysroot)) ||
        !request_path(request->assets_root, QFLI_DRIVER_RESOURCES,
                      toolchain->resources, sizeof(toolchain->resources))) return false;
    const int local_native = qfli_driver_open_absolute(
        toolchain->native_directory, O_RDONLY | O_DIRECTORY);
    const int local_assets = qfli_driver_open_absolute(
        request->assets_root, O_RDONLY | O_DIRECTORY);
    if (local_native < 0 || local_assets < 0) {
        if (local_native >= 0) close(local_native);
        if (local_assets >= 0) close(local_assets);
        return false;
    }
    const int compiler_fd = qfli_driver_open_absolute(toolchain->compiler, O_RDONLY);
    const int linker_fd = qfli_driver_open_absolute(toolchain->linker, O_RDONLY);
    const int executor_fd = qfli_driver_open_absolute(toolchain->executor, O_RDONLY);
    const int runtime_fd = qfli_driver_open_absolute(toolchain->runtime, O_RDONLY);
    struct stat status;
    bool valid = compiler_fd >= 0 && linker_fd >= 0 && executor_fd >= 0 && runtime_fd >= 0 &&
        fstat(compiler_fd, &status) == 0 && S_ISREG(status.st_mode) &&
        (status.st_mode & 0111u) != 0 && qfli_driver_verify_pie(compiler_fd, abi) &&
        fstat(linker_fd, &status) == 0 && S_ISREG(status.st_mode) &&
        (status.st_mode & 0111u) != 0 && qfli_driver_verify_pie(linker_fd, abi) &&
        fstat(executor_fd, &status) == 0 && S_ISREG(status.st_mode) &&
        (status.st_mode & 0111u) != 0 && qfli_driver_verify_pie(executor_fd, abi) &&
        fstat(runtime_fd, &status) == 0 && S_ISREG(status.st_mode);
    if (compiler_fd >= 0) close(compiler_fd);
    if (linker_fd >= 0) close(linker_fd);
    if (executor_fd >= 0) close(executor_fd);
    if (runtime_fd >= 0) close(runtime_fd);
    const char *triple_directory = strcmp(abi, "arm64-v8a") == 0
        ? "aarch64-linux-android" : "x86_64-linux-android";
    const char *cpu_directory = strcmp(abi, "arm64-v8a") == 0
        ? "aarch64" : "x86_64";
    char required_paths[8][QFLI_DRIVER_PATH_CAPACITY];
    const int required_count = snprintf(
        required_paths[0], sizeof(required_paths[0]),
        "sysroot/usr/lib/%s/21/crtbegin_so.o", triple_directory);
    const int end_count = snprintf(
        required_paths[1], sizeof(required_paths[1]),
        "sysroot/usr/lib/%s/21/crtend_so.o", triple_directory);
    const int libc_count = snprintf(
        required_paths[2], sizeof(required_paths[2]),
        "sysroot/usr/lib/%s/21/libc.so", triple_directory);
    const int libcxx_count = snprintf(
        required_paths[3], sizeof(required_paths[3]),
        "sysroot/usr/lib/%s/21/libc++.so", triple_directory);
    const int atomic_count = snprintf(
        required_paths[4], sizeof(required_paths[4]),
        "sysroot/usr/lib/%s/libatomic.a", triple_directory);
    const int unwind_count = snprintf(
        required_paths[5], sizeof(required_paths[5]),
        "sysroot/usr/lib/%s/libunwind.a", triple_directory);
    const int builtins_count = snprintf(
        required_paths[6], sizeof(required_paths[6]),
        "lib/clang/15.0.7/lib/linux/libclang_rt.builtins-%s-android.a",
        cpu_directory);
    const char *required_paths_fixed[] = {
        "sysroot/usr/include/stdio.h",
        "sysroot/usr/include/c++/v1/vector",
        "lib/clang/15.0.7/include/stddef.h"
    };
    valid = valid && required_count > 0 &&
        (size_t)required_count < sizeof(required_paths[0]) && end_count > 0 &&
        (size_t)end_count < sizeof(required_paths[1]) && libc_count > 0 &&
        (size_t)libc_count < sizeof(required_paths[2]) && libcxx_count > 0 &&
        (size_t)libcxx_count < sizeof(required_paths[3]) && atomic_count > 0 &&
        (size_t)atomic_count < sizeof(required_paths[4]) && unwind_count > 0 &&
        (size_t)unwind_count < sizeof(required_paths[5]) && builtins_count > 0 &&
        (size_t)builtins_count < sizeof(required_paths[6]);
    for (size_t i = 0; valid && i < sizeof(required_paths_fixed) /
                                      sizeof(required_paths_fixed[0]); ++i) {
        valid = open_regular_relative(local_assets, required_paths_fixed[i]);
    }
    for (size_t i = 0; valid && i < 7u; ++i) {
        valid = open_regular_relative(local_assets, required_paths[i]);
    }
    if (valid) {
        (void)snprintf(toolchain->target, sizeof(toolchain->target), "%s%s",
                       triple, QFLI_DRIVER_API);
    }
    if (!valid) {
        close(local_native);
        close(local_assets);
        return false;
    }
    *native_fd = local_native;
    *assets_fd = local_assets;
    return true;
}

static bool is_source_entry(const char *entry, const char *language) {
    const char *dot = strrchr(entry, '.');
    if (dot == NULL) return false;
    if (strcmp(language, "c") == 0) return strcmp(dot, ".c") == 0;
    return strcmp(language, "cpp") == 0 &&
        (strcmp(dot, ".cpp") == 0 || strcmp(dot, ".cc") == 0 ||
         strcmp(dot, ".cxx") == 0);
}

static bool find_snapshot_entry(const qfli_driver_snapshot *snapshot,
                                const char *entry) {
    for (size_t i = 0; i < snapshot->count; ++i) {
        if (strcmp(snapshot->files[i].path, entry) == 0 &&
            S_ISREG(snapshot->files[i].identity.st_mode)) return true;
    }
    return false;
}

static const char *request_error_text(qfli_toolchain_request_status status) {
    switch (status) {
        case QFLI_TOOLCHAIN_REQUEST_WRONG_TYPE: return "A request field has the wrong type.";
        case QFLI_TOOLCHAIN_REQUEST_INVALID_PATH: return "A request path is invalid.";
        case QFLI_TOOLCHAIN_REQUEST_LIMIT_EXCEEDED: return "A request limit was exceeded.";
        case QFLI_TOOLCHAIN_REQUEST_NON_INTEGER: return "timeoutMs must be an integer.";
        case QFLI_TOOLCHAIN_REQUEST_INTEGER_RANGE: return "timeoutMs is outside the supported range.";
        default: return "The request fields are invalid.";
    }
}

static int emit_error(qfli_toolchain_event_writer *writer,
                      qfli_driver_capture *capture, const char *code,
                      const char *message, int exit_code) {
    const size_t length = strlen(message);
    size_t retained = length;
    if (retained > QFLI_DRIVER_RETAINED_BYTES - capture->retained_bytes) {
        retained = (size_t)(QFLI_DRIVER_RETAINED_BYTES - capture->retained_bytes);
        capture->truncated = true;
    }
    capture->retained_bytes += retained;
    const qfli_toolchain_request_status status = qfli_toolchain_events_write_error(
        writer, code, (const unsigned char *)message, retained, exit_code,
        capture->truncated);
    return status == QFLI_TOOLCHAIN_REQUEST_OK ? exit_code : 2;
}

static int emit_done(qfli_toolchain_event_writer *writer,
                     qfli_driver_capture *capture, int exit_code) {
    const qfli_toolchain_request_status status =
        qfli_toolchain_events_write_done(writer, exit_code, capture->truncated);
    return status == QFLI_TOOLCHAIN_REQUEST_OK ? exit_code : 2;
}

static size_t encode_scalar(uint32_t codepoint, unsigned char bytes[4]) {
    size_t length = 0;
    if (codepoint < 0x80u) {
        bytes[length++] = (unsigned char)codepoint;
    } else if (codepoint < 0x800u) {
        bytes[length++] = (unsigned char)(0xc0u | (codepoint >> 6));
        bytes[length++] = (unsigned char)(0x80u | (codepoint & 0x3fu));
    } else if (codepoint < 0x10000u) {
        bytes[length++] = (unsigned char)(0xe0u | (codepoint >> 12));
        bytes[length++] = (unsigned char)(0x80u | ((codepoint >> 6) & 0x3fu));
        bytes[length++] = (unsigned char)(0x80u | (codepoint & 0x3fu));
    } else {
        bytes[length++] = (unsigned char)(0xf0u | (codepoint >> 18));
        bytes[length++] = (unsigned char)(0x80u | ((codepoint >> 12) & 0x3fu));
        bytes[length++] = (unsigned char)(0x80u | ((codepoint >> 6) & 0x3fu));
        bytes[length++] = (unsigned char)(0x80u | (codepoint & 0x3fu));
    }
    return length;
}

static bool capture_append_scalar(qfli_driver_capture *capture,
                                  unsigned char *output, size_t capacity,
                                  size_t *length, uint32_t codepoint) {
    unsigned char encoded[4];
    const size_t width = encode_scalar(codepoint, encoded);
    if (capture->truncated || capture->transport_failed ||
        width > QFLI_DRIVER_RETAINED_BYTES - capture->retained_bytes) {
        capture->truncated = true;
        return true;
    }
    if (width > capacity - *length) return false;
    memcpy(output + *length, encoded, width);
    *length += width;
    capture->retained_bytes += width;
    return true;
}

static bool normalize_capture_byte(qfli_driver_capture *capture, int stream_id,
                                   unsigned char byte, unsigned char *output,
                                   size_t capacity, size_t *length) {
    qfli_toolchain_utf8_stream *stream = &capture->streams[stream_id];
    for (;;) {
        if (stream->length == 0) {
            if (byte < 0x80u) {
                return capture_append_scalar(capture, output, capacity, length, byte);
            }
            size_t expected = 0;
            if (byte >= 0xc2u && byte <= 0xdfu) expected = 2u;
            else if (byte >= 0xe0u && byte <= 0xefu) expected = 3u;
            else if (byte >= 0xf0u && byte <= 0xf4u) expected = 4u;
            if (expected == 0) {
                return capture_append_scalar(capture, output, capacity, length, 0xfffdu);
            }
            stream->bytes[0] = byte;
            stream->length = 1u;
            stream->expected = expected;
            return true;
        }
        if ((byte & 0xc0u) != 0x80u) {
            stream->length = 0;
            stream->expected = 0;
            if (!capture_append_scalar(capture, output, capacity, length, 0xfffdu)) return false;
            continue;
        }
        stream->bytes[stream->length++] = byte;
        if (stream->length < stream->expected) return true;
        uint32_t codepoint = 0;
        size_t width = 0;
        bool incomplete = false;
        const bool valid = decode_utf8(stream->bytes, stream->length,
                                       &codepoint, &width, &incomplete);
        stream->length = 0;
        stream->expected = 0;
        if (!valid || incomplete || width == 0) {
            return capture_append_scalar(capture, output, capacity, length, 0xfffdu);
        }
        return capture_append_scalar(capture, output, capacity, length, codepoint);
    }
}

static qfli_toolchain_request_status capture_write_normalized(
    qfli_driver_capture *capture, const char *event,
    const unsigned char *bytes, size_t length) {
    size_t offset = 0;
    while (offset < length && !capture->truncated && !capture->transport_failed) {
        size_t count = length - offset;
        if (count > QFLI_TOOLCHAIN_EVENT_MAX_TEXT_CHUNK_BYTES) {
            count = QFLI_TOOLCHAIN_EVENT_MAX_TEXT_CHUNK_BYTES;
            while (count > 0 && offset + count < length &&
                   (bytes[offset + count] & 0xc0u) == 0x80u) --count;
        }
        if (count == 0) return QFLI_TOOLCHAIN_REQUEST_INVALID_ARGUMENT;
        const qfli_toolchain_request_status status = qfli_toolchain_events_write_text(
            capture->writer, event, bytes + offset, count);
        if (status == QFLI_TOOLCHAIN_REQUEST_LIMIT_EXCEEDED) {
            capture->truncated = true;
            break;
        }
        if (status != QFLI_TOOLCHAIN_REQUEST_OK) {
            capture->transport_failed = true;
            return status;
        }
        offset += count;
    }
    return QFLI_TOOLCHAIN_REQUEST_OK;
}

static qfli_toolchain_request_status capture_feed(qfli_driver_capture *capture,
                                                   const char *event,
                                                   const unsigned char *bytes,
                                                   size_t length) {
    const int stream_id = strcmp(event, "stdout") == 0 ? 0 : 1;
    unsigned char normalized[DRIVER_READ_BYTES * 3u + 16u];
    size_t normalized_length = 0;
    for (size_t i = 0; i < length; ++i) {
        if (!normalize_capture_byte(capture, stream_id, bytes[i], normalized,
                                    sizeof(normalized), &normalized_length)) {
            capture->transport_failed = true;
            return QFLI_TOOLCHAIN_REQUEST_LIMIT_EXCEEDED;
        }
    }
    return capture_write_normalized(capture, event, normalized, normalized_length);
}

static qfli_toolchain_request_status capture_finish_stream(
    qfli_driver_capture *capture, const char *event) {
    const int stream_id = strcmp(event, "stdout") == 0 ? 0 : 1;
    qfli_toolchain_utf8_stream *stream = &capture->streams[stream_id];
    if (stream->length != 0) {
        stream->length = 0;
        stream->expected = 0;
        unsigned char replacement[3];
        memcpy(replacement, k_replacement, sizeof(replacement));
        if (!capture->truncated && !capture->transport_failed) {
            if (sizeof(replacement) > QFLI_DRIVER_RETAINED_BYTES - capture->retained_bytes) {
                capture->truncated = true;
            } else {
                capture->retained_bytes += sizeof(replacement);
                const qfli_toolchain_request_status status = capture_write_normalized(
                    capture, event, replacement, sizeof(replacement));
                if (status != QFLI_TOOLCHAIN_REQUEST_OK) return status;
            }
        }
    }
    const qfli_toolchain_request_status status =
        qfli_toolchain_events_finish_text(capture->writer, event);
    if (status == QFLI_TOOLCHAIN_REQUEST_LIMIT_EXCEEDED) {
        capture->truncated = true;
        return QFLI_TOOLCHAIN_REQUEST_OK;
    }
    if (status != QFLI_TOOLCHAIN_REQUEST_OK) capture->transport_failed = true;
    return status;
}

static bool children_of(pid_t parent, pid_t *children, size_t capacity,
                        size_t *count) {
    char path[96];
    const int written = snprintf(path, sizeof(path),
        "/proc/%ld/task/%ld/children", (long)parent, (long)parent);
    if (written <= 0 || (size_t)written >= sizeof(path)) return false;
    const int fd = open(path, O_RDONLY | O_CLOEXEC);
    if (fd < 0) return errno == ENOENT || errno == ESRCH;
    char buffer[65536];
    size_t length = 0;
    bool ok = true;
    for (;;) {
        const ssize_t amount = read(fd, buffer + length, sizeof(buffer) - length);
        if (amount < 0 && errno == EINTR) continue;
        if (amount < 0) { ok = false; break; }
        if (amount == 0) break;
        length += (size_t)amount;
        if (length == sizeof(buffer)) { ok = false; break; }
    }
    close(fd);
    if (!ok) return false;
    size_t offset = 0;
    while (offset < length) {
        while (offset < length && (buffer[offset] == ' ' || buffer[offset] == '\n' ||
                                    buffer[offset] == '\t')) ++offset;
        if (offset == length) break;
        if (buffer[offset] < '0' || buffer[offset] > '9' || *count >= capacity) return false;
        uint64_t value = 0;
        while (offset < length && buffer[offset] >= '0' && buffer[offset] <= '9') {
            value = value * 10u + (uint64_t)(buffer[offset++] - '0');
            if (value > (uint64_t)INT32_MAX) return false;
        }
        if (value <= 1u) return false;
        children[(*count)++] = (pid_t)value;
        if (offset < length && buffer[offset] != ' ' && buffer[offset] != '\n' &&
            buffer[offset] != '\t') return false;
    }
    return true;
}

static bool gather_descendants(pid_t parent, pid_t *processes,
                               size_t capacity, size_t *count,
                               size_t depth) {
    if (depth >= DRIVER_TREE_DEPTH) return false;
    pid_t direct[DRIVER_MAX_CHILDREN];
    size_t direct_count = 0;
    bool complete = children_of(parent, direct, DRIVER_MAX_CHILDREN, &direct_count);
    for (size_t i = 0; i < direct_count; ++i) {
        if (*count >= capacity) return false;
        /* Retain every discovered PID even if its subtree cannot be read. */
        processes[(*count)++] = direct[i];
        if (!gather_descendants(direct[i], processes, capacity, count, depth + 1u))
            complete = false;
    }
    return complete;
}

static bool signal_descendants(int signal_number) {
    pid_t processes[DRIVER_MAX_CHILDREN];
    size_t count = 0;
    bool complete = gather_descendants(getpid(), processes, DRIVER_MAX_CHILDREN,
                                       &count, 0);
    /* Descendants precede their ancestors when signalling. A failed branch
     * must not suppress signals to the known leader or to other branches. */
    while (count != 0) {
        if (kill(processes[--count], signal_number) != 0 && errno != ESRCH)
            complete = false;
    }
    return complete;
}

static bool has_descendants(bool *complete) {
    pid_t processes[DRIVER_MAX_CHILDREN];
    size_t count = 0;
    *complete = gather_descendants(getpid(), processes, DRIVER_MAX_CHILDREN,
                                   &count, 0);
    return !*complete || count != 0;
}

static bool reap_cleanup_children(pid_t main_child, bool *main_reaped) {
    for (size_t attempt = 0; attempt < DRIVER_MAX_CHILDREN; ++attempt) {
        const pid_t result = waitpid(-1, NULL, WNOHANG);
        if (result > 0) {
            if (result == main_child) *main_reaped = true;
            continue;
        }
        if (result == 0) return true;
        if (errno == EINTR) continue;
        if (errno == ECHILD) { *main_reaped = true; return true; }
        return false;
    }
    return false;
}

static bool read_bounded_fd(int fd, const struct timespec *deadline,
                            bool wait_for_eof, qfli_driver_input *input,
                            bool from_pipe) {
    input->bytes = malloc(QFLI_DRIVER_STDIN_BYTES + 1u);
    if (input->bytes == NULL) return false;
    input->length = 0;
    input->capacity = QFLI_DRIVER_STDIN_BYTES + 1u;
    input->too_large = false;
    const int old_flags = from_pipe ? fcntl(fd, F_GETFL) : -1;
    if (from_pipe && (old_flags < 0 || fcntl(fd, F_SETFL, old_flags | O_NONBLOCK) != 0)) {
        free(input->bytes); input->bytes = NULL; return false;
    }
    bool ok = true;
    for (;;) {
        if (g_cancel_requested || milliseconds_until(deadline) == 0) { ok = false; break; }
        const ssize_t amount = read(fd, input->bytes + input->length,
                                    QFLI_DRIVER_STDIN_BYTES + 1u - input->length);
        if (amount < 0 && errno == EINTR) continue;
        if (amount < 0 && from_pipe && (errno == EAGAIN || errno == EWOULDBLOCK)) {
            struct pollfd descriptor = {fd, POLLIN | POLLHUP, 0};
            int wait = (int)milliseconds_until(deadline);
            if (wait > DRIVER_POLL_MS) wait = DRIVER_POLL_MS;
            const int result = poll(&descriptor, 1, wait);
            if (result < 0 && errno != EINTR) { ok = false; break; }
            continue;
        }
        if (amount < 0) { ok = false; break; }
        if (amount == 0) break;
        input->length += (size_t)amount;
        if (input->length > QFLI_DRIVER_STDIN_BYTES) {
            input->too_large = true;
            ok = false;
            break;
        }
        if (!wait_for_eof) break;
    }
    if (from_pipe && old_flags >= 0) (void)fcntl(fd, F_SETFL, old_flags);
    if (!ok) {
        memset(input->bytes, 0, input->capacity);
        free(input->bytes); input->bytes = NULL; input->length = 0;
    }
    return ok;
}

static void input_destroy(qfli_driver_input *input) {
    if (input->bytes != NULL) {
        memset(input->bytes, 0, input->capacity);
        free(input->bytes);
    }
    memset(input, 0, sizeof(*input));
}

static bool read_project_fallback(int project_fd, const struct timespec *deadline,
                                  qfli_driver_input *input) {
    const int fd = qfli_driver_open_relative(project_fd, "input.txt",
                                            O_RDONLY | O_NONBLOCK);
    if (fd < 0) {
        if (errno != ENOENT) return false;
        input->bytes = calloc(1u, 1u);
        input->capacity = 1u;
        input->length = 0;
        return input->bytes != NULL;
    }
    struct stat status;
    if (fstat(fd, &status) != 0 || !S_ISREG(status.st_mode) || status.st_uid != geteuid()) {
        close(fd);
        return false;
    }
    const bool ok = read_bounded_fd(fd, deadline, true, input, false);
    close(fd);
    return ok;
}

static bool set_nonblocking(int fd) {
    const int flags = fcntl(fd, F_GETFL);
    return flags >= 0 && fcntl(fd, F_SETFL, flags | O_NONBLOCK) == 0;
}

static void close_if_open(int *fd) {
    if (*fd >= 0) close(*fd);
    *fd = -1;
}

static bool make_pipe(int descriptors[2]) {
    descriptors[0] = descriptors[1] = -1;
    return pipe2(descriptors, O_CLOEXEC) == 0;
}

static bool child_prepare(pid_t expected_parent, int output_fd,
                          int error_fd, int input_fd, int project_fd) {
    restore_child_signals();
    if (!enable_parent_death_signal(expected_parent)) return false;
    if (dup2(input_fd, STDIN_FILENO) < 0 ||
        dup2(output_fd, STDOUT_FILENO) < 0 ||
        dup2(error_fd, STDERR_FILENO) < 0) return false;
    if (fchdir(project_fd) != 0) return false;
    return true;
}

static void child_write_setup(int fd, unsigned char result) {
    (void)write_bytes(fd, &result, 1u);
    close(fd);
}

static void child_run_program(const qfli_driver_toolchain *toolchain,
                              const char *program_path, bool cpp,
                              char *const *program_argv, size_t program_argc,
                              const char *work_path, int setup_fd,
                              const struct timespec *deadline) {
    static char path_environment[] = "PATH=/system/bin:/system/xbin";
    char library_environment[QFLI_DRIVER_PATH_CAPACITY + 32u];
    char temporary_environment[QFLI_DRIVER_PATH_CAPACITY + 16u];
    if (snprintf(library_environment, sizeof(library_environment),
                 "LD_LIBRARY_PATH=%s", toolchain->native_directory) < 0 ||
        snprintf(temporary_environment, sizeof(temporary_environment),
                 "TMPDIR=%s", work_path) < 0) {
        child_write_setup(setup_fd, 1u);
        _exit(125);
    }
    char *environment[] = {library_environment, temporary_environment,
                           path_environment, NULL};
    environ = environment;
    setvbuf(stdout, NULL, _IOLBF, 0);
    setvbuf(stderr, NULL, _IONBF, 0);
    if (cpp) {
        void *runtime = dlopen(toolchain->runtime, RTLD_NOW | RTLD_LOCAL);
        if (runtime == NULL) {
            (void)fprintf(stderr, "QFLI toolchain: cannot load C++ runtime\n");
            child_write_setup(setup_fd, 1u);
            _exit(125);
        }
    }
    qfli_child_result_kind fence = operation_fence(deadline);
    if (fence != QFLI_CHILD_EXITED)
        _exit(fence == QFLI_CHILD_CANCELLED ? 130 : 124);
    void *library = dlopen(program_path, RTLD_NOW | RTLD_LOCAL);
    if (library == NULL) {
        (void)fprintf(stderr, "QFLI toolchain: cannot load compiled program\n");
        child_write_setup(setup_fd, 1u);
        _exit(125);
    }
    (void)dlerror();
    int (*entry)(int, char **) = (int (*)(int, char **))dlsym(library, "main");
    if (dlerror() != NULL || entry == NULL || program_argc > (size_t)INT32_MAX) {
        (void)fprintf(stderr, "QFLI toolchain: compiled program has no main\n");
        child_write_setup(setup_fd, 1u);
        _exit(125);
    }
    fence = operation_fence(deadline);
    if (fence != QFLI_CHILD_EXITED)
        _exit(fence == QFLI_CHILD_CANCELLED ? 130 : 124);
    child_write_setup(setup_fd, 0u);
    const int result = entry((int)program_argc, (char **)program_argv);
    (void)fflush(NULL);
    /* Match the installed executor: exit runs user atexit hooks and C++
     * destructors registered during dlopen or main. */
    exit(result);
}

static bool read_setup_status(int *fd, bool *failed, bool *closed) {
    unsigned char value;
    for (;;) {
        const ssize_t amount = read(*fd, &value, 1u);
        if (amount < 0 && errno == EINTR) continue;
        if (amount < 0 && (errno == EAGAIN || errno == EWOULDBLOCK)) return true;
        if (amount < 0) return false;
        if (amount == 0) { close_if_open(fd); *closed = true; return true; }
        *failed = value != 0u;
        close_if_open(fd);
        *closed = true;
        return true;
    }
}

static bool drain_output_fd(int *fd, const char *event,
                            qfli_driver_capture *capture,
                            const struct timespec *deadline, bool honor_cancel) {
    unsigned char bytes[DRIVER_READ_BYTES];
    /* A hot pipe (including discarded output after truncation) must yield to
     * the other stream, stdin, waitpid and the cancellation/deadline fence. */
    for (size_t turn = 0; turn < DRIVER_DRAIN_READS; ++turn) {
        if ((honor_cancel && g_cancel_requested) ||
            milliseconds_until(deadline) == 0) return true;
        const ssize_t amount = read(*fd, bytes, sizeof(bytes));
        if (amount < 0 && errno == EINTR) continue;
        if (amount < 0 && (errno == EAGAIN || errno == EWOULDBLOCK)) return true;
        if (amount < 0) return false;
        if (amount == 0) {
            close_if_open(fd);
            const qfli_toolchain_request_status status =
                capture_finish_stream(capture, event);
            return status == QFLI_TOOLCHAIN_REQUEST_OK;
        }
        const qfli_toolchain_request_status status =
            capture_feed(capture, event, bytes, (size_t)amount);
        if (status != QFLI_TOOLCHAIN_REQUEST_OK &&
            status != QFLI_TOOLCHAIN_REQUEST_LIMIT_EXCEEDED) return false;
    }
    return true;
}

static bool poll_output_once(int *stdout_fd, int *stderr_fd,
                             qfli_driver_capture *capture, int wait_ms,
                             const struct timespec *deadline) {
    struct pollfd descriptors[2];
    nfds_t count = 0;
    if (*stdout_fd >= 0) descriptors[count++] = (struct pollfd){*stdout_fd, POLLIN | POLLHUP, 0};
    if (*stderr_fd >= 0) descriptors[count++] = (struct pollfd){*stderr_fd, POLLIN | POLLHUP, 0};
    const int result = poll(descriptors, count, wait_ms);
    if (result < 0 && errno != EINTR) return false;
    bool ok = true;
    if (*stdout_fd >= 0 && !drain_output_fd(stdout_fd, "stdout", capture,
                                           deadline, false)) ok = false;
    if (*stderr_fd >= 0 && !drain_output_fd(stderr_fd, "stderr", capture,
                                           deadline, false)) ok = false;
    if (!ok) return false;
    return true;
}

static bool wait_for_children_cleanup(pid_t main_child, bool main_reaped,
                                      int *stdout_fd, int *stderr_fd,
                                      qfli_driver_capture *capture) {
    bool ok = true;
    for (int phase = 0; phase < 2; ++phase) {
        const int signal_number = phase == 0 ? SIGTERM : SIGKILL;
        const int grace = phase == 0 ? DRIVER_TERM_GRACE_MS : DRIVER_KILL_GRACE_MS;
        struct timespec deadline;
        const bool clock_ok = make_deadline(grace, &deadline);
        if (!clock_ok) ok = false;
        for (;;) {
            /* The known direct child is independent of procfs enumeration.
             * Never block waiting for it, even if enumeration or capture fails. */
            if (!main_reaped && kill(main_child, signal_number) != 0 && errno != ESRCH)
                ok = false;
            if (!signal_descendants(signal_number)) ok = false;
            if (!reap_cleanup_children(main_child, &main_reaped)) ok = false;
            pid_t processes[DRIVER_MAX_CHILDREN];
            size_t count = 0;
            const bool complete = gather_descendants(
                getpid(), processes, DRIVER_MAX_CHILDREN, &count, 0);
            if (!complete) ok = false;
            if (main_reaped && complete && count == 0 &&
                *stdout_fd < 0 && *stderr_fd < 0) return ok;
            const int64_t remaining = clock_ok ? milliseconds_until(&deadline) : 0;
            if (remaining == 0) break;
            const int wait = remaining < DRIVER_POLL_MS ? (int)remaining : DRIVER_POLL_MS;
            if (!poll_output_once(stdout_fd, stderr_fd, capture, wait, &deadline))
                ok = false;
        }
    }
    if (!reap_cleanup_children(main_child, &main_reaped)) ok = false;
    bool complete = false;
    if (has_descendants(&complete) || !main_reaped) ok = false;
    if (*stdout_fd >= 0) {
        close_if_open(stdout_fd);
        if (capture_finish_stream(capture, "stdout") != QFLI_TOOLCHAIN_REQUEST_OK) ok = false;
    }
    if (*stderr_fd >= 0) {
        close_if_open(stderr_fd);
        if (capture_finish_stream(capture, "stderr") != QFLI_TOOLCHAIN_REQUEST_OK) ok = false;
    }
    return ok;
}

static qfli_child_result capture_child(
    const qfli_driver_toolchain *toolchain, int project_fd,
    const char *work_path, const char *program_path, bool run_program, bool cpp,
    char *const *arguments, size_t argument_count,
    const unsigned char *input, size_t input_length,
    const struct timespec *deadline, qfli_driver_capture *capture) {
    qfli_child_result result = {QFLI_CHILD_SETUP_FAILED, 125, false, 0};
    result.kind = operation_fence(deadline);
    if (result.kind != QFLI_CHILD_EXITED) {
        result.exit_code = result.kind == QFLI_CHILD_CANCELLED ? 130 : 124;
        return result;
    }
    result.kind = QFLI_CHILD_SETUP_FAILED;
    int output_pipe[2], error_pipe[2], input_pipe[2], setup_pipe[2];
    if (!make_pipe(output_pipe)) return result;
    if (!make_pipe(error_pipe)) { close(output_pipe[0]); close(output_pipe[1]); return result; }
    if (run_program && !make_pipe(input_pipe)) {
        close(output_pipe[0]); close(output_pipe[1]);
        close(error_pipe[0]); close(error_pipe[1]);
        return result;
    }
    if (!run_program) input_pipe[0] = input_pipe[1] = -1;
    if (!make_pipe(setup_pipe)) {
        close(output_pipe[0]); close(output_pipe[1]);
        close(error_pipe[0]); close(error_pipe[1]);
        close_if_open(&input_pipe[0]); close_if_open(&input_pipe[1]);
        return result;
    }
    const pid_t expected_parent = getpid();
    const pid_t parent_group = getpgrp();
    result.kind = operation_fence(deadline);
    if (result.kind != QFLI_CHILD_EXITED) {
        close(output_pipe[0]); close(output_pipe[1]);
        close(error_pipe[0]); close(error_pipe[1]);
        close_if_open(&input_pipe[0]); close_if_open(&input_pipe[1]);
        close(setup_pipe[0]); close(setup_pipe[1]);
        result.exit_code = result.kind == QFLI_CHILD_CANCELLED ? 130 : 124;
        return result;
    }
    result.kind = QFLI_CHILD_SETUP_FAILED;
    const pid_t child = fork();
    if (child < 0) {
        close(output_pipe[0]); close(output_pipe[1]);
        close(error_pipe[0]); close(error_pipe[1]);
        close_if_open(&input_pipe[0]); close_if_open(&input_pipe[1]);
        close(setup_pipe[0]); close(setup_pipe[1]);
        return result;
    }
    if (child == 0) {
        close(output_pipe[0]);
        close(error_pipe[0]);
        close(setup_pipe[0]);
        int input_fd = STDIN_FILENO;
        if (run_program) {
            close(input_pipe[1]);
            input_fd = input_pipe[0];
        } else {
            input_fd = open("/dev/null", O_RDONLY | O_CLOEXEC);
        }
        if (input_fd < 0 || !child_prepare(expected_parent, output_pipe[1],
                                           error_pipe[1], input_fd, project_fd)) {
            child_write_setup(setup_pipe[1], 1u);
            _exit(125);
        }
        const qfli_child_result_kind fence = operation_fence(deadline);
        if (fence != QFLI_CHILD_EXITED)
            _exit(fence == QFLI_CHILD_CANCELLED ? 130 : 124);
        close(output_pipe[1]);
        close(error_pipe[1]);
        if (input_fd != STDIN_FILENO) close(input_fd);
        if (run_program) {
            close(input_pipe[0]);
            if (getpgrp() != parent_group) {
                child_write_setup(setup_pipe[1], 1u);
                _exit(125);
            }
            child_run_program(toolchain, program_path, cpp, arguments,
                              argument_count, work_path, setup_pipe[1], deadline);
        }
        if (getpgrp() != parent_group) {
            child_write_setup(setup_pipe[1], 1u);
            _exit(125);
        }
        char library_environment[QFLI_DRIVER_PATH_CAPACITY + 32u];
        char temporary_environment[QFLI_DRIVER_PATH_CAPACITY + 16u];
        if (snprintf(library_environment, sizeof(library_environment),
                     "LD_LIBRARY_PATH=%s", toolchain->native_directory) < 0 ||
            snprintf(temporary_environment, sizeof(temporary_environment),
                     "TMPDIR=%s", work_path) < 0) {
            child_write_setup(setup_pipe[1], 1u);
            _exit(125);
        }
        char path_environment[] = "PATH=/system/bin:/system/xbin";
        char *environment[] = {library_environment, temporary_environment,
                               path_environment, NULL};
        const qfli_child_result_kind launch_fence = operation_fence(deadline);
        if (launch_fence != QFLI_CHILD_EXITED)
            _exit(launch_fence == QFLI_CHILD_CANCELLED ? 130 : 124);
        execve(toolchain->compiler, arguments, environment);
        (void)fprintf(stderr, "QFLI toolchain: cannot start compiler\n");
        child_write_setup(setup_pipe[1], 1u);
        _exit(127);
    }
    close(output_pipe[1]);
    close(error_pipe[1]);
    close_if_open(&input_pipe[0]);
    close(setup_pipe[1]);
    int output_fd = output_pipe[0], error_fd = error_pipe[0];
    int input_fd = run_program ? input_pipe[1] : -1;
    int setup_fd = setup_pipe[0];
    if (!set_nonblocking(output_fd) || !set_nonblocking(error_fd) ||
        (input_fd >= 0 && !set_nonblocking(input_fd)) || !set_nonblocking(setup_fd)) {
        close_if_open(&output_fd); close_if_open(&error_fd);
        close_if_open(&input_fd); close_if_open(&setup_fd);
        result.kind = wait_for_children_cleanup(child, false, &output_fd,
                                                &error_fd, capture)
            ? QFLI_CHILD_SETUP_FAILED : QFLI_CHILD_CLEANUP_FAILED;
        return result;
    }
    if (run_program && input_length == 0) close_if_open(&input_fd);
    if (getpgid(child) != parent_group) {
        close_if_open(&input_fd); close_if_open(&setup_fd);
        result.kind = wait_for_children_cleanup(child, false, &output_fd,
                                                &error_fd, capture)
            ? QFLI_CHILD_SETUP_FAILED : QFLI_CHILD_CLEANUP_FAILED;
        close_if_open(&output_fd); close_if_open(&error_fd);
        return result;
    }
    size_t input_offset = 0;
    bool setup_failed = false, setup_closed = false, child_finished = false;
    int wait_status = 0;
    qfli_child_result_kind forced_kind = QFLI_CHILD_EXITED;
    while (!child_finished || output_fd >= 0 || error_fd >= 0 || input_fd >= 0 || setup_fd >= 0) {
        if (g_cancel_requested) { forced_kind = QFLI_CHILD_CANCELLED; break; }
        if (milliseconds_until(deadline) == 0) { forced_kind = QFLI_CHILD_TIMED_OUT; break; }
        if (!child_finished) {
            const pid_t waited = waitpid(child, &wait_status, WNOHANG);
            if (waited == child) child_finished = true;
            else if (waited < 0 && errno != EINTR) {
                forced_kind = QFLI_CHILD_SETUP_FAILED;
                break;
            }
        }
        bool tree_complete = false;
        if (child_finished && has_descendants(&tree_complete)) {
            forced_kind = tree_complete ? QFLI_CHILD_ORPHANED : QFLI_CHILD_CLEANUP_FAILED;
            break;
        }
        struct pollfd descriptors[4];
        nfds_t count = 0;
        if (output_fd >= 0) descriptors[count++] = (struct pollfd){output_fd, POLLIN | POLLHUP, 0};
        if (error_fd >= 0) descriptors[count++] = (struct pollfd){error_fd, POLLIN | POLLHUP, 0};
        if (input_fd >= 0) descriptors[count++] = (struct pollfd){input_fd, POLLOUT | POLLHUP, 0};
        if (setup_fd >= 0) descriptors[count++] = (struct pollfd){setup_fd, POLLIN | POLLHUP, 0};
        int wait_ms = (int)milliseconds_until(deadline);
        if (wait_ms > DRIVER_POLL_MS) wait_ms = DRIVER_POLL_MS;
        const int polled = poll(descriptors, count, wait_ms);
        if (polled < 0 && errno != EINTR) { forced_kind = QFLI_CHILD_SETUP_FAILED; break; }
        forced_kind = operation_fence(deadline);
        if (forced_kind != QFLI_CHILD_EXITED) break;
        if (output_fd >= 0 && !drain_output_fd(&output_fd, "stdout", capture, deadline, true)) {
            forced_kind = QFLI_CHILD_TRANSPORT_FAILED; break;
        }
        if (error_fd >= 0 && !drain_output_fd(&error_fd, "stderr", capture, deadline, true)) {
            forced_kind = QFLI_CHILD_TRANSPORT_FAILED; break;
        }
        forced_kind = operation_fence(deadline);
        if (forced_kind != QFLI_CHILD_EXITED) break;
        if (input_fd >= 0) {
            for (size_t turn = 0; turn < DRIVER_DRAIN_READS && input_offset < input_length; ++turn) {
                const ssize_t amount = write(input_fd, input + input_offset,
                                             input_length - input_offset);
                if (amount < 0 && errno == EINTR) continue;
                if (amount < 0 && (errno == EAGAIN || errno == EWOULDBLOCK)) break;
                if (amount < 0 && errno == EPIPE) { close_if_open(&input_fd); break; }
                if (amount <= 0) { forced_kind = QFLI_CHILD_SETUP_FAILED; break; }
                input_offset += (size_t)amount;
            }
            if (forced_kind != QFLI_CHILD_EXITED) break;
            if (input_fd >= 0 && input_offset == input_length) close_if_open(&input_fd);
        }
        if (setup_fd >= 0 && !read_setup_status(&setup_fd, &setup_failed, &setup_closed)) {
            forced_kind = QFLI_CHILD_SETUP_FAILED;
            break;
        }
        if (capture->transport_failed) {
            forced_kind = QFLI_CHILD_TRANSPORT_FAILED;
            break;
        }
    }
    close_if_open(&input_fd);
    close_if_open(&setup_fd);
    if (forced_kind == QFLI_CHILD_EXITED) forced_kind = operation_fence(deadline);
    bool tree_complete = false;
    if (forced_kind == QFLI_CHILD_EXITED && has_descendants(&tree_complete))
        forced_kind = tree_complete ? QFLI_CHILD_ORPHANED : QFLI_CHILD_CLEANUP_FAILED;
    if (forced_kind != QFLI_CHILD_EXITED) {
        const bool cleaned = wait_for_children_cleanup(
            child, child_finished, &output_fd, &error_fd, capture);
        result.kind = cleaned ? forced_kind : QFLI_CHILD_CLEANUP_FAILED;
        result.exit_code = result.kind == QFLI_CHILD_TIMED_OUT ? 124 :
            (result.kind == QFLI_CHILD_CANCELLED ? 130 : 125);
        close_if_open(&output_fd); close_if_open(&error_fd);
        return result;
    }
    result.exit_code = process_exit_code(wait_status);
    result.signaled = WIFSIGNALED(wait_status);
    result.signal_number = result.signaled ? WTERMSIG(wait_status) : 0;
    result.kind = setup_failed ? QFLI_CHILD_SETUP_FAILED : QFLI_CHILD_EXITED;
    return result;
}

typedef enum {
    QFLI_DRIVER_SETUP_OK,
    QFLI_DRIVER_SETUP_BAD_REQUEST,
    QFLI_DRIVER_SETUP_TOOLCHAIN_UNAVAILABLE,
    QFLI_DRIVER_SETUP_INTERNAL,
    QFLI_DRIVER_SETUP_INSUFFICIENT_SPACE
} qfli_driver_setup_result;

typedef struct {
    const char *code;
    const char *text;
    int exit_code;
} qfli_driver_failure;

static bool output_parent_path(const char *output_path, char *parent,
                               size_t capacity) {
    const size_t length = strlen(output_path);
    if (length == 0 || length >= capacity) return false;
    memcpy(parent, output_path, length + 1u);
    char *slash = strrchr(parent, '/');
    if (slash == NULL) return false;
    if (slash == parent) parent[1] = '\0';
    else *slash = '\0';
    return true;
}

static bool output_name_is_free(int output_fd) {
    struct stat status;
    if (fstatat(output_fd, DRIVER_FINAL_NAME, &status, AT_SYMLINK_NOFOLLOW) == 0)
        return false;
    return errno == ENOENT;
}

static qfli_driver_setup_result workspace_open_roots(
    const qfli_toolchain_request *request,
    qfli_driver_workspace *workspace,
    qfli_driver_toolchain *toolchain) {
    workspace->project_fd = qfli_driver_open_absolute(
        request->project_root, O_RDONLY | O_DIRECTORY);
    workspace->output_fd = qfli_driver_open_absolute(
        request->output_dir, O_RDONLY | O_DIRECTORY);
    if (!check_directory(workspace->project_fd, geteuid(), false) ||
        !check_directory(workspace->output_fd, geteuid(), true)) {
        return QFLI_DRIVER_SETUP_BAD_REQUEST;
    }
    char parent_path[QFLI_DRIVER_PATH_CAPACITY];
    if (!output_parent_path(request->output_dir, parent_path,
                            sizeof(parent_path))) {
        return QFLI_DRIVER_SETUP_BAD_REQUEST;
    }
    workspace->output_parent_fd = qfli_driver_open_absolute(
        parent_path, O_RDONLY | O_DIRECTORY);
    if (!check_directory(workspace->output_parent_fd, geteuid(), false)) {
        return QFLI_DRIVER_SETUP_BAD_REQUEST;
    }
    if (strcmp(request->action, "compile") == 0 &&
        !output_name_is_free(workspace->output_fd)) {
        return QFLI_DRIVER_SETUP_BAD_REQUEST;
    }
    if (!open_toolchain(request, toolchain,
                        &workspace->native_fd, &workspace->assets_fd)) {
        return QFLI_DRIVER_SETUP_TOOLCHAIN_UNAVAILABLE;
    }
    struct stat native_status;
    if (!check_directory(workspace->assets_fd, geteuid(), false) ||
        fstat(workspace->native_fd, &native_status) != 0 ||
        !S_ISDIR(native_status.st_mode)) {
        return QFLI_DRIVER_SETUP_TOOLCHAIN_UNAVAILABLE;
    }
    if (!disjoint_directories(workspace->project_fd, workspace->output_fd) ||
        !disjoint_directories(workspace->project_fd, workspace->assets_fd) ||
        !disjoint_directories(workspace->output_fd, workspace->assets_fd)) {
        return QFLI_DRIVER_SETUP_BAD_REQUEST;
    }
    if (!disjoint_directories(workspace->native_fd, workspace->project_fd) ||
        !disjoint_directories(workspace->native_fd, workspace->output_fd) ||
        !disjoint_directories(workspace->native_fd, workspace->assets_fd)) {
        return QFLI_DRIVER_SETUP_TOOLCHAIN_UNAVAILABLE;
    }
    return QFLI_DRIVER_SETUP_OK;
}

static qfli_driver_setup_result workspace_create(
    const qfli_toolchain_request *request,
    qfli_driver_workspace *workspace,
    const qfli_driver_snapshot *snapshot) {
    for (unsigned int attempt = 0; attempt < 128u; ++attempt) {
        const int length = snprintf(workspace->work_name,
                                    sizeof(workspace->work_name),
                                    "%s%ld-%u", DRIVER_WORK_NAME,
                                    (long)getpid(), attempt);
        if (length <= 0 || (size_t)length >= sizeof(workspace->work_name))
            return QFLI_DRIVER_SETUP_INTERNAL;
        if (mkdirat(workspace->output_parent_fd, workspace->work_name, 0700) == 0)
            break;
        if (errno != EEXIST) {
            return errno == ENOSPC || errno == EDQUOT
                ? QFLI_DRIVER_SETUP_INSUFFICIENT_SPACE
                : QFLI_DRIVER_SETUP_INTERNAL;
        }
        workspace->work_name[0] = '\0';
    }
    if (workspace->work_name[0] == '\0') return QFLI_DRIVER_SETUP_INTERNAL;
    workspace->work_fd = openat(workspace->output_parent_fd,
                                workspace->work_name,
                                O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC);
    if (workspace->work_fd < 0 || fchmod(workspace->work_fd, 0700) != 0)
        return errno == ENOSPC || errno == EDQUOT
            ? QFLI_DRIVER_SETUP_INSUFFICIENT_SPACE
            : QFLI_DRIVER_SETUP_INTERNAL;
    struct stat work_status;
    if (fstat(workspace->work_fd, &work_status) != 0 ||
        !S_ISDIR(work_status.st_mode) || work_status.st_uid != geteuid() ||
        (work_status.st_mode & 0777u) != 0700u) {
        return QFLI_DRIVER_SETUP_INTERNAL;
    }
    char parent_path[QFLI_DRIVER_PATH_CAPACITY];
    if (!output_parent_path(request->output_dir, parent_path,
                            sizeof(parent_path))) {
        return QFLI_DRIVER_SETUP_INTERNAL;
    }
    const int path_length = snprintf(
        workspace->work_path, sizeof(workspace->work_path), "%s%s%s",
        parent_path, parent_path[1] == '\0' ? "" : "/", workspace->work_name);
    if (path_length <= 0 || (size_t)path_length >= sizeof(workspace->work_path))
        return QFLI_DRIVER_SETUP_INTERNAL;
    if (mkdirat(workspace->work_fd, "project", 0700) != 0)
        return errno == ENOSPC || errno == EDQUOT
            ? QFLI_DRIVER_SETUP_INSUFFICIENT_SPACE
            : QFLI_DRIVER_SETUP_INTERNAL;
    const int private_project = openat(workspace->work_fd, "project",
                                       O_RDONLY | O_DIRECTORY | O_NOFOLLOW |
                                           O_CLOEXEC);
    if (private_project < 0 || fchmod(private_project, 0700) != 0) {
        if (private_project >= 0) close(private_project);
        return errno == ENOSPC || errno == EDQUOT
            ? QFLI_DRIVER_SETUP_INSUFFICIENT_SPACE
            : QFLI_DRIVER_SETUP_INTERNAL;
    }
    if (!qfli_driver_snapshot_copy(workspace->project_fd, private_project,
                                   snapshot)) {
        close(private_project);
        return errno == ENOSPC || errno == EDQUOT
            ? QFLI_DRIVER_SETUP_INSUFFICIENT_SPACE
            : QFLI_DRIVER_SETUP_BAD_REQUEST;
    }
    close(workspace->project_fd);
    workspace->project_fd = private_project;
    return QFLI_DRIVER_SETUP_OK;
}

static bool workspace_remove_private(qfli_driver_workspace *workspace) {
    bool ok = true;
    if (workspace->project_fd >= 0) {
        if (close(workspace->project_fd) != 0) ok = false;
        workspace->project_fd = -1;
    }
    if (workspace->work_fd >= 0) {
        if (close(workspace->work_fd) != 0) ok = false;
        workspace->work_fd = -1;
    }
    if (workspace->work_name[0] != '\0') {
        if (workspace->output_parent_fd < 0 ||
            !qfli_driver_remove_tree(workspace->output_parent_fd,
                                     workspace->work_name)) {
            ok = false;
        }
        workspace->work_name[0] = '\0';
    }
    return ok;
}

static void workspace_close(qfli_driver_workspace *workspace) {
    close_if_open(&workspace->project_fd);
    close_if_open(&workspace->work_fd);
    close_if_open(&workspace->output_fd);
    close_if_open(&workspace->assets_fd);
    close_if_open(&workspace->native_fd);
    close_if_open(&workspace->output_parent_fd);
}

static bool verify_program_file(int root_fd, const char *name, const char *abi,
                                char sha256[65], uint64_t *size) {
    const int fd = qfli_driver_open_relative(root_fd, name, O_RDONLY);
    if (fd < 0) return false;
    struct stat before;
    bool valid = fstat(fd, &before) == 0 && S_ISREG(before.st_mode) &&
        before.st_uid == geteuid() && before.st_nlink == 1 &&
        before.st_size > 0 &&
        (uint64_t)before.st_size <= QFLI_DRIVER_ARTIFACT_BYTES &&
        qfli_driver_verify_shared(fd, abi) && fchmod(fd, 0400) == 0 &&
        qfli_driver_hash_fd(fd, QFLI_DRIVER_ARTIFACT_BYTES, sha256, size);
    struct stat after;
    valid = valid && fstat(fd, &after) == 0 && after.st_uid == geteuid() &&
        after.st_nlink == 1 && (after.st_mode & 0222u) == 0;
    close(fd);
    return valid;
}

static bool publish_program(qfli_driver_workspace *workspace, const char *abi,
                            qfli_toolchain_artifact *artifact,
                            char artifact_sha256[65],
                            const struct timespec *deadline) {
    char sha256[65];
    uint64_t size = 0;
    if (!verify_program_file(workspace->work_fd, DRIVER_PENDING_NAME, abi,
                             sha256, &size) ||
        operation_fence(deadline) != QFLI_CHILD_EXITED) return false;
    if (linkat(workspace->work_fd, DRIVER_PENDING_NAME,
               workspace->output_fd, DRIVER_FINAL_NAME, 0) != 0) return false;
    if (unlinkat(workspace->work_fd, DRIVER_PENDING_NAME, 0) != 0) {
        (void)unlinkat(workspace->output_fd, DRIVER_FINAL_NAME, 0);
        return false;
    }
    char published_hash[65];
    uint64_t published_size = 0;
    if (!verify_program_file(workspace->output_fd, DRIVER_FINAL_NAME, abi,
                             published_hash, &published_size) ||
        published_size != size || strcmp(published_hash, sha256) != 0 ||
        operation_fence(deadline) != QFLI_CHILD_EXITED) {
        (void)unlinkat(workspace->output_fd, DRIVER_FINAL_NAME, 0);
        return false;
    }
    memcpy(artifact_sha256, sha256, sizeof(sha256));
    artifact->id = "program";
    artifact->path = DRIVER_FINAL_NAME;
    artifact->type = "native-shared-object";
    artifact->size = size;
    artifact->sha256 = artifact_sha256;
    artifact->abi = abi;
    artifact->run_mode = "native-shared-object";
    return true;
}

static void raw_preaccept_error(void) {
    (void)write_bytes(STDERR_FILENO, k_preaccept_error,
                      sizeof(k_preaccept_error) - 1u);
}

static qfli_driver_failure input_failure(const qfli_driver_input *input,
                                        const struct timespec *deadline) {
    if (input->too_large) {
        return (qfli_driver_failure){"payload_too_large",
                                    "The input exceeded its byte limit.", 2};
    }
    if (g_cancel_requested) {
        return (qfli_driver_failure){"cancelled", "The operation was cancelled.", 130};
    }
    if (milliseconds_until(deadline) == 0) {
        return (qfli_driver_failure){"timeout", "The operation timed out.", 124};
    }
    return (qfli_driver_failure){"internal", "The driver could not read input.", 125};
}

static qfli_driver_failure setup_failure(qfli_driver_setup_result result) {
    switch (result) {
        case QFLI_DRIVER_SETUP_BAD_REQUEST:
            return (qfli_driver_failure){"bad_request",
                                         "A request path or project is invalid.", 2};
        case QFLI_DRIVER_SETUP_TOOLCHAIN_UNAVAILABLE:
            return (qfli_driver_failure){"toolchain_unavailable",
                                         "The leased Android toolchain is unavailable.", 125};
        case QFLI_DRIVER_SETUP_INSUFFICIENT_SPACE:
            return (qfli_driver_failure){"insufficient_space",
                                         "The private workspace could not be created.", 125};
        case QFLI_DRIVER_SETUP_INTERNAL:
        case QFLI_DRIVER_SETUP_OK:
        default:
            return (qfli_driver_failure){"internal",
                                         "The driver could not prepare its workspace.", 125};
    }
}

static qfli_driver_failure child_failure(qfli_child_result result,
                                         bool compiling) {
    switch (result.kind) {
        case QFLI_CHILD_TIMED_OUT:
            return (qfli_driver_failure){"timeout", "The operation timed out.", 124};
        case QFLI_CHILD_CANCELLED:
            return (qfli_driver_failure){"cancelled", "The operation was cancelled.", 130};
        case QFLI_CHILD_ORPHANED:
            return compiling
                ? (qfli_driver_failure){"internal",
                    "The compiler exited with an orphaned descendant process.", 125}
                : (qfli_driver_failure){"run_failed",
                    "The program exited with an orphaned descendant process.", 125};
        case QFLI_CHILD_TRANSPORT_FAILED:
            return (qfli_driver_failure){"internal",
                "The driver could not capture child output.", 125};
        case QFLI_CHILD_CLEANUP_FAILED:
            return (qfli_driver_failure){"internal",
                "The child process cleanup could not be completed.", 125};
        case QFLI_CHILD_SETUP_FAILED:
            return compiling
                ? (qfli_driver_failure){"internal",
                    "The compiler process could not be supervised.", 125}
                : (qfli_driver_failure){"run_failed",
                    "The compiled program could not be loaded.", 125};
        case QFLI_CHILD_EXITED:
        default:
            return (qfli_driver_failure){"internal",
                                         "The child process failed.", 125};
    }
}

static bool check_operation(const struct timespec *deadline,
                            qfli_driver_failure *failure) {
    const qfli_child_result_kind fence = operation_fence(deadline);
    if (fence == QFLI_CHILD_EXITED) return true;
    *failure = child_failure((qfli_child_result){.kind = fence}, false);
    return false;
}

static bool append_argument(char **arguments, size_t capacity, size_t *count,
                            const char *argument) {
    if (*count + 1u >= capacity) return false;
    arguments[(*count)++] = (char *)argument;
    return true;
}

static bool build_compiler_arguments(const qfli_toolchain_request *request,
                                     const qfli_driver_toolchain *toolchain,
                                     const qfli_driver_workspace *workspace,
                                     bool linking,
                                     char *object_path, size_t object_capacity,
                                     char *program_path, size_t program_capacity,
                                     char **arguments, size_t argument_capacity,
                                     size_t *argument_count,
                                     char storage[5][QFLI_DRIVER_PATH_CAPACITY]) {
    const bool cpp = strcmp(request->language, "cpp") == 0;
    if (!qfli_driver_join(object_path, object_capacity, workspace->work_path,
                          DRIVER_OBJECT_NAME) ||
        !qfli_driver_join(program_path, program_capacity, workspace->work_path,
                          DRIVER_PENDING_NAME)) return false;
    int length = snprintf(storage[0], QFLI_DRIVER_PATH_CAPACITY,
                          "--target=%s", toolchain->target);
    if (length <= 0 || (size_t)length >= QFLI_DRIVER_PATH_CAPACITY) return false;
    length = snprintf(storage[1], QFLI_DRIVER_PATH_CAPACITY,
                      "--sysroot=%s", toolchain->sysroot);
    if (length <= 0 || (size_t)length >= QFLI_DRIVER_PATH_CAPACITY) return false;
    length = snprintf(storage[2], QFLI_DRIVER_PATH_CAPACITY,
                      "--ld-path=%s", toolchain->linker);
    if (length <= 0 || (size_t)length >= QFLI_DRIVER_PATH_CAPACITY) return false;
    if (cpp && !qfli_driver_join(storage[3], QFLI_DRIVER_PATH_CAPACITY,
                                 toolchain->sysroot,
                                 "usr/include/c++/v1")) return false;

    size_t count = 0;
    if (!append_argument(arguments, argument_capacity, &count,
                         toolchain->compiler) ||
        !append_argument(arguments, argument_capacity, &count, storage[0]) ||
        !append_argument(arguments, argument_capacity, &count, storage[1]) ||
        !append_argument(arguments, argument_capacity, &count, "-resource-dir") ||
        !append_argument(arguments, argument_capacity, &count,
                         toolchain->resources) ||
        !append_argument(arguments, argument_capacity, &count, "-fPIC") ||
        !append_argument(arguments, argument_capacity, &count,
                         cpp ? "--driver-mode=g++" : "--driver-mode=gcc")) {
        return false;
    }
    if (linking) {
        if ((cpp && !append_argument(arguments, argument_capacity, &count,
                                      "-stdlib=libc++")) ||
            !append_argument(arguments, argument_capacity, &count,
                             "--rtlib=compiler-rt") ||
            !append_argument(arguments, argument_capacity, &count,
                             "--unwindlib=libunwind") ||
            !append_argument(arguments, argument_capacity, &count, storage[2]) ||
            !append_argument(arguments, argument_capacity, &count,
                             "-Wl,-z,defs") ||
            !append_argument(arguments, argument_capacity, &count,
                "-Wl,-z,max-page-size=16384,-z,common-page-size=16384") ||
            !append_argument(arguments, argument_capacity, &count, "-latomic") ||
            !append_argument(arguments, argument_capacity, &count, "-lm") ||
            !append_argument(arguments, argument_capacity, &count, "-shared") ||
            !append_argument(arguments, argument_capacity, &count, object_path) ||
            !append_argument(arguments, argument_capacity, &count, "-o") ||
            !append_argument(arguments, argument_capacity, &count, program_path)) {
            return false;
        }
    } else {
        if (!append_argument(arguments, argument_capacity, &count,
                             cpp ? "-std=c++20" : "-std=c17") ||
            !append_argument(arguments, argument_capacity, &count, "-I") ||
            !append_argument(arguments, argument_capacity, &count, ".")) {
            return false;
        }
        if (cpp &&
            (!append_argument(arguments, argument_capacity, &count,
                              "-stdlib=libc++") ||
             !append_argument(arguments, argument_capacity, &count,
                              "-nostdinc++") ||
             !append_argument(arguments, argument_capacity, &count, "-isystem") ||
             !append_argument(arguments, argument_capacity, &count, storage[3]))) {
            return false;
        }
        /* Clang expands @response files before option parsing, including after
         * --. Prefix the canonical relative filename instead of passing caller
         * bytes as an option/response-file token. Keep the source path unchanged
         * in the request and snapshot, with exactly one selected input. */
        if (!qfli_driver_join(storage[4], QFLI_DRIVER_PATH_CAPACITY,
                              ".", request->entry)) return false;
        if (!append_argument(arguments, argument_capacity, &count, "-c") ||
            !append_argument(arguments, argument_capacity, &count, storage[4]) ||
            !append_argument(arguments, argument_capacity, &count, "-o") ||
            !append_argument(arguments, argument_capacity, &count, object_path)) {
            return false;
        }
    }
    arguments[count] = NULL;
    *argument_count = count;
    return true;
}

static bool make_program_arguments(const qfli_toolchain_request *request,
                                   char ***arguments, size_t *argument_count) {
    char **program_argv = calloc(request->argc + 2u, sizeof(*program_argv));
    if (program_argv == NULL) return false;
    const char *basename = strrchr(request->entry, '/');
    program_argv[0] = (char *)(basename == NULL ? request->entry : basename + 1);
    for (size_t i = 0; i < request->argc; ++i)
        program_argv[i + 1u] = (char *)request->argv[i];
    *arguments = program_argv;
    *argument_count = request->argc + 1u;
    return true;
}

int main(int argc, char **argv) {
    if (argc != 3 || argv == NULL || argv[1] == NULL || argv[2] == NULL ||
        strcmp(argv[1], "--qfli-request") != 0) {
        raw_preaccept_error();
        return 2;
    }

    qfli_toolchain_request_document document = {0};
    qfli_toolchain_request_error request_error = {QFLI_TOOLCHAIN_REQUEST_OK, 0};
    if (qfli_toolchain_request_read_owned_file(argv[2], &document,
                                               &request_error) !=
        QFLI_TOOLCHAIN_REQUEST_OK) {
        qfli_toolchain_request_destroy(&document);
        raw_preaccept_error();
        return 2;
    }

    qfli_toolchain_event_writer writer;
    if (qfli_toolchain_events_init(&writer, STDOUT_FILENO,
                                    &document.request) !=
            QFLI_TOOLCHAIN_REQUEST_OK ||
        qfli_toolchain_events_write_accepted(&writer,
                                              &document.request) !=
            QFLI_TOOLCHAIN_REQUEST_OK) {
        qfli_toolchain_request_destroy(&document);
        return 2;
    }

    qfli_driver_capture capture = {0};
    capture.writer = &writer;
    qfli_driver_workspace workspace = {
        .project_fd = -1, .output_fd = -1, .assets_fd = -1, .native_fd = -1,
        .work_fd = -1, .output_parent_fd = -1
    };
    qfli_driver_toolchain toolchain = {0};
    qfli_driver_snapshot snapshot = {0};
    qfli_driver_input input = {0};
    qfli_driver_failure failure = {NULL, NULL, 0};
    qfli_toolchain_artifact artifact = {0};
    char artifact_sha256[65] = {0};
    bool artifact_ready = false;
    bool artifact_published = false;
    bool completed = false;
    int final_exit_code = 125;
    struct timespec deadline = {0};
    bool deadline_started = false;

    const qfli_toolchain_request_semantics semantics =
        qfli_toolchain_request_validate(&document, &request_error);
    if (semantics != QFLI_TOOLCHAIN_REQUEST_SEMANTICS_OK) {
        failure = semantics == QFLI_TOOLCHAIN_REQUEST_SEMANTICS_BAD_REQUEST
            ? (qfli_driver_failure){"bad_request",
                request_error_text(request_error.status), 2}
            : (qfli_driver_failure){"internal",
                "The driver could not validate the request.", 125};
        goto finish;
    }
    const qfli_toolchain_request *request = &document.request;
    if (strcmp(request->action, "compile") != 0 &&
        strcmp(request->action, "run") != 0) {
        failure = (qfli_driver_failure){"unsupported_action",
                                        "The requested action is unsupported.", 2};
        goto finish;
    }
    if (strcmp(request->language, "c") != 0 &&
        strcmp(request->language, "cpp") != 0) {
        failure = (qfli_driver_failure){"unsupported_language",
                                        "The requested language is unsupported.", 2};
        goto finish;
    }
    if (!is_source_entry(request->entry, request->language)) {
        failure = (qfli_driver_failure){"bad_request",
                                        "The entry extension does not match its language.", 2};
        goto finish;
    }
    if (!install_signal_handlers()) {
        failure = (qfli_driver_failure){"internal",
                                        "The driver could not install supervision handlers.", 125};
        goto finish;
    }
    if (prctl(PR_SET_CHILD_SUBREAPER, 1, 0, 0, 0) != 0) {
        failure = (qfli_driver_failure){"internal",
                                        "The driver could not supervise child processes.", 125};
        goto finish;
    }
    if (!make_deadline(request->timeout_ms, &deadline)) {
        failure = (qfli_driver_failure){"internal",
                                        "The driver could not start its deadline.", 125};
        goto finish;
    }
    deadline_started = true;
    if (!read_bounded_fd(STDIN_FILENO, &deadline, true, &input, true)) {
        failure = input_failure(&input, &deadline);
        goto finish;
    }
    if (strcmp(request->action, "compile") == 0 && request->stdin_present) {
        failure = (qfli_driver_failure){"bad_request",
                                        "Compile does not accept request input.", 2};
        goto finish;
    }
    if ((strcmp(request->action, "compile") == 0 && input.length != 0) ||
        (strcmp(request->action, "run") == 0 && !request->stdin_present &&
         input.length != 0)) {
        failure = (qfli_driver_failure){"bad_request",
                                        "The request sent bytes for an absent input.", 2};
        goto finish;
    }

    qfli_driver_setup_result setup = workspace_open_roots(
        request, &workspace, &toolchain);
    if (setup != QFLI_DRIVER_SETUP_OK) {
        failure = setup_failure(setup);
        goto finish;
    }
    if (!qfli_driver_snapshot_read(workspace.project_fd, &snapshot)) {
        failure = (qfli_driver_failure){"bad_request",
                                        "The project snapshot is invalid.", 2};
        goto finish;
    }
    if (!find_snapshot_entry(&snapshot, request->entry)) {
        failure = (qfli_driver_failure){"bad_request",
                                        "The selected entry is missing from the project.", 2};
        goto finish;
    }
    setup = workspace_create(request, &workspace, &snapshot);
    if (setup != QFLI_DRIVER_SETUP_OK) {
        failure = setup_failure(setup);
        goto finish;
    }
    if (strcmp(request->action, "run") == 0 && !request->stdin_present) {
        input_destroy(&input);
        if (!read_project_fallback(workspace.project_fd, &deadline, &input)) {
            failure = input_failure(&input, &deadline);
            goto finish;
        }
    }
    if (!check_operation(&deadline, &failure)) goto finish;

    char object_path[QFLI_DRIVER_PATH_CAPACITY];
    char program_path[QFLI_DRIVER_PATH_CAPACITY];
    char compiler_storage[5][QFLI_DRIVER_PATH_CAPACITY];
    char *compiler_arguments[32];
    size_t compiler_argument_count = 0;
    if (!build_compiler_arguments(request, &toolchain, &workspace, false,
                                  object_path, sizeof(object_path),
                                  program_path, sizeof(program_path),
                                  compiler_arguments,
                                  sizeof(compiler_arguments) /
                                      sizeof(compiler_arguments[0]),
                                  &compiler_argument_count, compiler_storage)) {
        failure = (qfli_driver_failure){"internal",
                                        "The compiler arguments could not be prepared.", 125};
        goto finish;
    }
    qfli_child_result child_result = capture_child(
        &toolchain, workspace.project_fd, workspace.work_path, NULL, false,
        strcmp(request->language, "cpp") == 0, compiler_arguments,
        compiler_argument_count, NULL, 0, &deadline, &capture);
    if (child_result.kind != QFLI_CHILD_EXITED) {
        failure = child_failure(child_result, true);
        goto finish;
    }
    if (child_result.exit_code != 0) {
        failure = (qfli_driver_failure){"compile_failed",
                                        "Compilation failed.", child_result.exit_code};
        goto finish;
    }

    if (!build_compiler_arguments(request, &toolchain, &workspace, true,
                                  object_path, sizeof(object_path),
                                  program_path, sizeof(program_path),
                                  compiler_arguments,
                                  sizeof(compiler_arguments) /
                                      sizeof(compiler_arguments[0]),
                                  &compiler_argument_count, compiler_storage)) {
        failure = (qfli_driver_failure){"internal",
                                        "The linker arguments could not be prepared.", 125};
        goto finish;
    }
    child_result = capture_child(
        &toolchain, workspace.project_fd, workspace.work_path, NULL, false,
        strcmp(request->language, "cpp") == 0, compiler_arguments,
        compiler_argument_count, NULL, 0, &deadline, &capture);
    if (child_result.kind != QFLI_CHILD_EXITED) {
        failure = child_failure(child_result, true);
        goto finish;
    }
    if (child_result.exit_code != 0) {
        failure = (qfli_driver_failure){"compile_failed",
                                        "Linking failed.", child_result.exit_code};
        goto finish;
    }
    char verified_hash[65];
    uint64_t verified_size = 0;
    const bool program_verified = verify_program_file(
        workspace.work_fd, DRIVER_PENDING_NAME, request->abi,
        verified_hash, &verified_size);
    if (!check_operation(&deadline, &failure)) goto finish;
    if (!program_verified) {
        failure = (qfli_driver_failure){"compile_failed",
                                        "The linked program failed verification.", 125};
        goto finish;
    }

    if (strcmp(request->action, "compile") == 0) {
        if (!publish_program(&workspace, request->abi, &artifact,
                             artifact_sha256, &deadline)) {
            if (!check_operation(&deadline, &failure)) goto finish;
            failure = errno == ENOSPC || errno == EDQUOT
                ? (qfli_driver_failure){"insufficient_space",
                    "The compiled artifact could not be published.", 125}
                : (qfli_driver_failure){"internal",
                    "The compiled artifact could not be published.", 125};
            goto finish;
        }
        artifact_ready = true;
        artifact_published = true;
        completed = true;
        final_exit_code = 0;
        goto finish;
    }

    char **program_arguments = NULL;
    size_t program_argument_count = 0;
    if (!make_program_arguments(request, &program_arguments,
                                &program_argument_count)) {
        failure = (qfli_driver_failure){"internal",
                                        "The program arguments could not be prepared.", 125};
        goto finish;
    }
    child_result = capture_child(
        &toolchain, workspace.project_fd, workspace.work_path, program_path, true,
        strcmp(request->language, "cpp") == 0, program_arguments,
        program_argument_count, input.bytes, input.length, &deadline, &capture);
    free(program_arguments);
    if (child_result.kind != QFLI_CHILD_EXITED) {
        failure = child_failure(child_result, false);
        goto finish;
    }
    completed = true;
    final_exit_code = child_result.exit_code;

finish:
    input_destroy(&input);
    qfli_driver_snapshot_destroy(&snapshot);
    if (!workspace_remove_private(&workspace)) {
        if (artifact_published && workspace.output_fd >= 0)
            (void)unlinkat(workspace.output_fd, DRIVER_FINAL_NAME, 0);
        artifact_published = false;
        artifact_ready = false;
        failure = (qfli_driver_failure){"internal",
                                        "The private workspace could not be removed.", 125};
        completed = false;
    }
    if (completed && deadline_started && !check_operation(&deadline, &failure)) {
        completed = false;
        artifact_ready = false;
    }
    if (failure.code != NULL) {
        if (artifact_published && workspace.output_fd >= 0)
            (void)unlinkat(workspace.output_fd, DRIVER_FINAL_NAME, 0);
        final_exit_code = emit_error(&writer, &capture, failure.code,
                                     failure.text, failure.exit_code);
    } else if (completed) {
        if (artifact_ready &&
            qfli_toolchain_events_write_artifact(&writer, &artifact) !=
                QFLI_TOOLCHAIN_REQUEST_OK) {
            if (artifact_published && workspace.output_fd >= 0)
                (void)unlinkat(workspace.output_fd, DRIVER_FINAL_NAME, 0);
            final_exit_code = emit_error(
                &writer, &capture, "internal",
                "The artifact event could not be written.", 125);
        } else if (emit_done(&writer, &capture, final_exit_code) != final_exit_code) {
            final_exit_code = 2;
        }
    } else {
        final_exit_code = emit_error(&writer, &capture, "internal",
                                     "The driver stopped unexpectedly.", 125);
    }
    workspace_close(&workspace);
    qfli_toolchain_request_destroy(&document);
    return final_exit_code;
}

