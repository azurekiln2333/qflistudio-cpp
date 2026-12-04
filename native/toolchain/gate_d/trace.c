/* Gate D only. Ordinary app -> ProcessBuilder -> this PIE -> own tracees.
 * No attach to unrelated processes, root, policy change, JNI, or hidden linker.
 * IMPORTANT: mmap/exec/read observation is not comprehensive dlopen tracing.
 * coverage.load is deliberately false and this implementation never returns a
 * successful Gate D result. Partial observed facts remain useful diagnostics.
 */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <elf.h>
#include <errno.h>
#include <fcntl.h>
#include <inttypes.h>
#include <limits.h>
#include <signal.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/prctl.h>
#include <sys/ptrace.h>
#include <sys/stat.h>
#include <sys/syscall.h>
#include <sys/types.h>
#include <sys/uio.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>
#ifdef __ANDROID__
#include <sys/system_properties.h>
#endif

#ifndef __WALL
#define __WALL 0x40000000
#endif
#define MAX_TASKS 512u
#define MAX_REASONS 48u
#define MAX_EVENTS 250000u
#define MAX_TRACE_BYTES (128u * 1024u * 1024u)
#define PATH_CAP 4096u
#define ARGV_CAP 65536u
/* The largest event is exec: at most ARGV_CAP + PATH_CAP input bytes,
 * each escaped to at most six JSON bytes, plus fixed keys and integers.
 * Reserve the whole event and footer before its first byte is written.
 * The footer contains at most 48 bounded reasons and one repeated reason. */
#define EVENT_RESERVE_BYTES (512u * 1024u)
#define FOOTER_RESERVE_BYTES (64u * 1024u)

typedef struct {
    const char *driver, *request, *trace, *out, *err;
    long timeout_ms;
    const char *variant;
} options;

typedef struct {
    FILE *file;
    uint64_t seq;
    char reasons[MAX_REASONS][160];
    size_t reason_count;
    bool recording, exec_ok, descendants_ok, reads_ok;
    pid_t root;
    long uid, api, page_size;
    int root_code, root_signal;
    bool root_exited;
} trace_writer;

static volatile sig_atomic_t cancelled;
static void cancel_trace(int number) { (void)number; cancelled = 1; }
static int64_t now_ms(void) {
    struct timespec value;
    if (clock_gettime(CLOCK_MONOTONIC, &value) != 0) return -1;
    return (int64_t)value.tv_sec * 1000 + value.tv_nsec / 1000000;
}
static void pause_briefly(void) {
    const struct timespec value = {0, 1000000L};
    (void)nanosleep(&value, NULL);
}
static void reason(trace_writer *w, const char *text) {
    for (size_t i = 0; i < w->reason_count; ++i)
        if (strcmp(w->reasons[i], text) == 0) return;
    if (w->reason_count == MAX_REASONS) return;
    (void)snprintf(w->reasons[w->reason_count++], sizeof(w->reasons[0]), "%s", text);
}
static void errno_reason(trace_writer *w, const char *operation, int error) {
    char text[160];
    (void)snprintf(text, sizeof(text), "%s:errno=%d", operation, error);
    reason(w, text);
}
static void json_string(FILE *file, const char *text) {
    fputc('"', file);
    for (const unsigned char *p = (const unsigned char *)text; *p != 0; ++p) {
        if (*p == '"' || *p == '\\') { fputc('\\', file); fputc(*p, file); }
        else if (*p < 0x20u || *p >= 0x7fu) fprintf(file, "\\u%04x", (unsigned)*p);
        else fputc(*p, file);
    }
    fputc('"', file);
}
#if defined(__x86_64__)
static bool begin_event(trace_writer *w, pid_t pid, const char *kind) {
    if (!w->recording) return false;
    const off_t position = ftello(w->file);
    if (w->seq >= MAX_EVENTS || position < 0 ||
        (uint64_t)position > MAX_TRACE_BYTES - EVENT_RESERVE_BYTES - FOOTER_RESERVE_BYTES) {
        reason(w, "event-buffer-overflow"); w->recording = false;
        w->exec_ok = w->descendants_ok = w->reads_ok = false; return false;
    }
    fprintf(w->file, "%s{\"seq\":%" PRIu64 ",\"kind\":", w->seq == 0 ? "" : ",", w->seq);
    json_string(w->file, kind);
    fprintf(w->file, ",\"pid\":%ld,\"observed\":true", (long)pid);
    ++w->seq;
    return true;
}
static void end_event(trace_writer *w) { fputc('}', w->file); }
#endif

/* Search-only traversal of all ancestors, no symlink at any component. The
 * final output parent must be private to this UID. Never truncate evidence. */
static int secure_open(const char *path, int flags, bool private_parent) {
    if (path == NULL || path[0] != '/' || strlen(path) >= PATH_CAP) { errno = EINVAL; return -1; }
    char copy[PATH_CAP]; strcpy(copy, path + 1);
    int directory = open("/", O_PATH | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC);
    if (directory < 0) return -1;
    char *cursor = copy;
    for (;;) {
        char *slash = strchr(cursor, '/');
        if (slash != NULL) *slash = '\0';
        if (*cursor == '\0' || strcmp(cursor, ".") == 0 || strcmp(cursor, "..") == 0) {
            close(directory); errno = EINVAL; return -1;
        }
        if (slash == NULL) {
            struct stat parent;
            if (private_parent && (fstat(directory, &parent) != 0 ||
                parent.st_uid != geteuid() || (parent.st_mode & 0077u) != 0)) {
                close(directory); errno = EPERM; return -1;
            }
            const int result = openat(directory, cursor, flags | O_CLOEXEC | O_NOFOLLOW | O_NONBLOCK, 0600);
            const int saved = errno; close(directory); errno = saved;
            return result;
        }
        const int next = openat(directory, cursor, O_PATH | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC);
        const int saved = errno; close(directory); errno = saved;
        if (next < 0) return -1;
        directory = next; cursor = slash + 1;
    }
}
static bool read_link(const char *path, char result[PATH_CAP]) {
    const ssize_t length = readlink(path, result, PATH_CAP - 1u);
    if (length <= 0 || (size_t)length >= PATH_CAP - 1u) return false;
    result[length] = '\0'; return true;
}
static const char *basename_of(const char *path) {
    const char *slash = strrchr(path, '/'); return slash == NULL ? path : slash + 1;
}
static bool parse_options(int argc, char **argv, options *o) {
    memset(o, 0, sizeof(*o));
    if (argc != 13) return false;
    for (int i = 1; i < argc; i += 2) {
        const char **slot = NULL;
        if (strcmp(argv[i], "--driver") == 0) slot = &o->driver;
        else if (strcmp(argv[i], "--request") == 0) slot = &o->request;
        else if (strcmp(argv[i], "--trace") == 0) slot = &o->trace;
        else if (strcmp(argv[i], "--stdout") == 0) slot = &o->out;
        else if (strcmp(argv[i], "--stderr") == 0) slot = &o->err;
        else if (strcmp(argv[i], "--timeout-ms") == 0) {
            if (o->timeout_ms != 0 || strcmp(argv[i + 1], "120000") != 0) return false;
            o->timeout_ms = 120000; continue;
        } else return false;
        if (*slot != NULL || argv[i + 1][0] != '/') return false;
        *slot = argv[i + 1];
    }
    if (o->driver == NULL || o->request == NULL || o->trace == NULL || o->out == NULL || o->err == NULL || o->timeout_ms == 0) return false;
    const char *name = basename_of(o->driver);
    if (strcmp(name, "libqfli_toolchain.so") == 0) o->variant = "baseline";
    else if (strcmp(name, "libqfli_gate_d_mapped.so") == 0) o->variant = "mapped";
    else return false;
    const char *paths[] = {o->driver, o->request, o->trace, o->out, o->err};
    for (size_t i = 0; i < 5u; ++i)
        for (size_t j = i + 1u; j < 5u; ++j)
            if (strcmp(paths[i], paths[j]) == 0) return false;
    char self[PATH_CAP];
    if (!read_link("/proc/self/exe", self)) return false;
    char *slash = strrchr(self, '/');
    if (slash == NULL) return false;
    slash[1] = '\0';
    return strncmp(o->driver, self, strlen(self)) == 0 &&
        strchr(o->driver + strlen(self), '/') == NULL;
}
static long read_api(void) {
#ifdef __ANDROID__
    char text[PROP_VALUE_MAX];
    if (__system_property_get("ro.build.version.sdk", text) <= 0) return -1;
    char *end = NULL;
    const long result = strtol(text, &end, 10);
    return end != text && *end == '\0' ? result : -1;
#else
    return -1;
#endif
}
static void observe_identity(trace_writer *w, pid_t pid) {
    char path[80];
    (void)snprintf(path, sizeof(path), "/proc/%ld/status", (long)pid);
    FILE *status = fopen(path, "re");
    if (status != NULL) {
        char line[512]; unsigned long real_uid, effective_uid, saved_uid, filesystem_uid;
        while (fgets(line, sizeof(line), status) != NULL) {
            if (sscanf(line, "Uid:\t%lu\t%lu\t%lu\t%lu", &real_uid, &effective_uid, &saved_uid, &filesystem_uid) == 4) {
                if (real_uid == effective_uid && real_uid == saved_uid && real_uid == filesystem_uid)
                    w->uid = (long)real_uid;
                break;
            }
        }
        fclose(status);
    }
    (void)snprintf(path, sizeof(path), "/proc/%ld/auxv", (long)pid);
    FILE *auxv = fopen(path, "re");
    if (auxv != NULL) {
        Elf64_auxv_t value;
        while (fread(&value, sizeof(value), 1u, auxv) == 1u) {
            if (value.a_type == AT_PAGESZ) { w->page_size = (long)value.a_un.a_val; break; }
            if (value.a_type == AT_NULL) break;
        }
        fclose(auxv);
    }
    if (w->uid < 0) reason(w, "tracee-uid-unavailable");
    else if (w->uid != (long)getuid() || getuid() != geteuid()) reason(w, "tracee-uid-mismatch");
    if (w->page_size <= 0 || w->page_size != sysconf(_SC_PAGESIZE)) reason(w, "tracee-page-size-unavailable-or-mismatch");
    if (w->api < 0) reason(w, "android-api-unavailable");
    else if (!((w->api == 29 && w->page_size == 4096) || (w->api >= 35 && w->page_size == 16384)))
        reason(w, "unsupported-gate-d-device-profile");
}
static void begin_trace(trace_writer *w, const options *o) {
    fputs("{\"schema\":\"gate-d-load-trace/1\",\"diagnosticOnly\":true,\"variant\":", w->file);
    json_string(w->file, o->variant);
    fprintf(w->file, ",\"process\":{\"pid\":%ld,\"uid\":%ld,\"api\":%ld,\"pageSize\":%ld},\"events\":[",
        (long)w->root, w->uid, w->api, w->page_size);
}
static bool finish_trace(trace_writer *w) {
    if (w->seq == 0) reason(w, "no-observed-events");
    if (!w->root_exited) reason(w, "driver-exit-unobserved");
    else if (w->root_code != 0 || w->root_signal != 0) reason(w, "driver-exit-nonzero");
    /* These syscall observations cannot establish a complete dlopen list,
     * including failed or non-executable loads. Never promote them to one. */
    reason(w, "dlopen-load-events-unavailable");
    fprintf(w->file, "],\"coverage\":{\"exec\":%s,\"load\":false,\"descendants\":%s,\"reads\":%s,"
        "\"mechanism\":\"ptrace-syscall\",\"loadScope\":\"all-file-backed-mappings\"},"
        "\"complete\":false,\"incompleteReason\":", w->exec_ok ? "true" : "false",
        w->descendants_ok ? "true" : "false", w->reads_ok ? "true" : "false");
    json_string(w->file, w->reasons[0]);
    fputs(",\"reasons\":[", w->file);
    for (size_t i = 0; i < w->reason_count; ++i) {
        if (i != 0) fputc(',', w->file);
        json_string(w->file, w->reasons[i]);
    }
    fputs("]}\n", w->file);
    const off_t length = ftello(w->file);
    const bool ok = length >= 0 && (uint64_t)length <= MAX_TRACE_BYTES &&
        fflush(w->file) == 0 && !ferror(w->file) && fsync(fileno(w->file)) == 0;
    const bool closed = fclose(w->file) == 0;
    return ok && closed;
}
static void emit_exit(trace_writer *w, pid_t pid, int status) {
    const int code = WIFEXITED(status) ? WEXITSTATUS(status) : 128 + WTERMSIG(status);
    const int number = WIFSIGNALED(status) ? WTERMSIG(status) : 0;
#if defined(__x86_64__)
    if (begin_event(w, pid, "exit")) {
        fprintf(w->file, ",\"code\":%d,\"signal\":%d", code, number); end_event(w);
    }
#endif
    if (pid == w->root) {
        w->root_exited = true; w->root_code = code; w->root_signal = number;
    }
}

#if defined(__x86_64__)
/* NT_PRSTATUS layout from Linux arch/x86/include/uapi/asm/ptrace.h. Keep
 * decoder explicitly x86_64; the ARM executable reports unsupported. */
typedef struct {
    uint64_t r15, r14, r13, r12, rbp, rbx, r11, r10, r9, r8, rax, rcx, rdx, rsi, rdi;
    uint64_t orig_rax, rip, cs, eflags, rsp, ss, fs_base, gs_base, ds, es, fs, gs;
} registers64;
typedef struct {
    pid_t pid, parent;
    bool active, newborn, in_call, exec_seen, syscalls_ok, initial_syscall_stop;
    long number;
    uint64_t args[6];
    char fd_path[PATH_CAP];
    int64_t offset;
    bool regular_fd, linker;
} task;
static task tasks[MAX_TASKS];
static bool primary_exec_seen;
static pid_t resolution_child;
static task *find_task(pid_t pid) {
    for (size_t i = 0; i < MAX_TASKS; ++i)
        if (tasks[i].active && tasks[i].pid == pid) return &tasks[i];
    return NULL;
}
static task *add_task(pid_t pid, pid_t parent, bool newborn) {
    task *existing = find_task(pid);
    if (existing != NULL) return existing;
    for (size_t i = 0; i < MAX_TASKS; ++i) {
        if (!tasks[i].active) {
            memset(&tasks[i], 0, sizeof(tasks[i]));
            tasks[i].active = true; tasks[i].pid = pid; tasks[i].parent = parent;
            tasks[i].newborn = newborn;
            tasks[i].syscalls_ok = true;
            tasks[i].initial_syscall_stop = true;
            return &tasks[i];
        }
    }
    return NULL;
}
static bool any_active(void) {
    for (size_t i = 0; i < MAX_TASKS; ++i) if (tasks[i].active) return true;
    return false;
}
static bool get_registers(pid_t pid, registers64 *r) {
    struct iovec data = {r, sizeof(*r)};
    return ptrace(PTRACE_GETREGSET, pid, (void *)(uintptr_t)NT_PRSTATUS, &data) == 0 && data.iov_len == sizeof(*r);
}
static bool observe_exec(trace_writer *w, task *t) {
    char path[PATH_CAP], link[80], args[ARGV_CAP];
    (void)snprintf(link, sizeof(link), "/proc/%ld/exe", (long)t->pid);
    if (!read_link(link, path)) return false;
    (void)snprintf(link, sizeof(link), "/proc/%ld/cmdline", (long)t->pid);
    const int fd = open(link, O_RDONLY | O_CLOEXEC);
    if (fd < 0) return false;
    size_t length = 0;
    while (length < sizeof(args)) {
        const ssize_t count = read(fd, args + length, sizeof(args) - length);
        if (count < 0 && errno == EINTR) continue;
        if (count < 0) { close(fd); return false; }
        if (count == 0) break;
        length += (size_t)count;
    }
    close(fd);
    if (length == 0 || length == sizeof(args) || args[length - 1u] != '\0') return false;
    if (!begin_event(w, t->pid, "exec")) return false;
    fputs(",\"path\":", w->file); json_string(w->file, path);
    fputs(",\"argv\":[", w->file);
    size_t index = 0, count = 0;
    while (index < length) {
        if (count++ != 0) fputc(',', w->file);
        json_string(w->file, args + index);
        index += strlen(args + index) + 1u;
    }
    fputc(']', w->file); end_event(w);
    t->linker = strcmp(basename_of(path), "libqfli-ld.lld-.so") == 0;
    t->exec_seen = true;
    if (t->pid == w->root) primary_exec_seen = true;
    return true;
}
static void map_event(trace_writer *w, pid_t pid, const char *file,
                      uint64_t address, uint64_t length, uint64_t offset,
                      unsigned protection, const char *source) {
    if (!begin_event(w, pid, "map")) return;
    fputs(",\"file\":", w->file); json_string(w->file, file);
    fprintf(w->file, ",\"address\":%" PRIu64 ",\"length\":%" PRIu64 ",\"offset\":%" PRIu64 ",\"protection\":%u,\"source\":",
        address, length, offset, protection);
    json_string(w->file, source); end_event(w);
}
static bool snapshot_maps(trace_writer *w, pid_t pid, const char *source) {
    char path[80]; (void)snprintf(path, sizeof(path), "/proc/%ld/maps", (long)pid);
    FILE *maps = fopen(path, "re");
    if (maps == NULL) return false;
    char line[PATH_CAP + 512u]; bool ok = true;
    while (fgets(line, sizeof(line), maps) != NULL) {
        if (strchr(line, '\n') == NULL) { ok = false; break; }
        unsigned long long start, end, offset, inode;
        unsigned major, minor; char permissions[5]; int consumed = 0;
        if (sscanf(line, "%llx-%llx %4s %llx %x:%x %llu %n", &start, &end,
            permissions, &offset, &major, &minor, &inode, &consumed) != 7 || end <= start) { ok = false; break; }
        char *file = line + consumed;
        while (*file == ' ') ++file;
        file[strcspn(file, "\n")] = '\0';
        if (*file != '/') continue;
        const unsigned prot = (permissions[0] == 'r' ? PROT_READ : 0u) |
            (permissions[1] == 'w' ? PROT_WRITE : 0u) | (permissions[2] == 'x' ? PROT_EXEC : 0u);
        map_event(w, pid, file, start, end - start, offset, prot, source);
    }
    if (ferror(maps)) ok = false;
    fclose(maps); return ok;
}
static bool resolve_fd(task *t, int fd) {
    char link[80]; (void)snprintf(link, sizeof(link), "/proc/%ld/fd/%d", (long)t->pid, fd);
    t->regular_fd = false; t->fd_path[0] = '\0';
    struct stat status;
    if (stat(link, &status) != 0) return false;
    if (!S_ISREG(status.st_mode)) return true;
    if (!read_link(link, t->fd_path) || t->fd_path[0] != '/') return false;
    if (strstr(t->fd_path, " (deleted)") != NULL) return false;
    t->regular_fd = true;
    return true;
}
static int64_t fd_offset(pid_t pid, int fd) {
    char path[80]; (void)snprintf(path, sizeof(path), "/proc/%ld/fdinfo/%d", (long)pid, fd);
    FILE *info = fopen(path, "re");
    if (info == NULL) return -1;
    char line[256]; long long value; int64_t result = -1;
    while (fgets(line, sizeof(line), info) != NULL)
        if (sscanf(line, "pos:\t%lld", &value) == 1) { result = value; break; }
    fclose(info); return result;
}
static bool read_syscall(long number) {
    return number == SYS_read || number == SYS_pread64 || number == SYS_readv ||
        number == SYS_preadv
#ifdef SYS_preadv2
        || number == SYS_preadv2
#endif
        ;
}
static void observe_call_entry(trace_writer *w, task *t, const registers64 *r) {
    t->number = (long)r->orig_rax;
    t->args[0] = r->rdi; t->args[1] = r->rsi; t->args[2] = r->rdx;
    t->args[3] = r->r10; t->args[4] = r->r8; t->args[5] = r->r9;
    t->regular_fd = false; t->offset = -1;
    if (t->number == SYS_mmap && (t->args[3] & MAP_ANONYMOUS) == 0) {
        if (!resolve_fd(t, (int)t->args[4])) reason(w, "mmap-fd-path-unavailable");
    } else if (read_syscall(t->number) && t->linker) {
        if (!resolve_fd(t, (int)t->args[0])) { w->reads_ok = false; reason(w, "linker-read-path-unavailable"); }
        if (t->regular_fd) {
            if (t->number == SYS_pread64) t->offset = (int64_t)t->args[3];
            else if (t->number == SYS_preadv
#ifdef SYS_preadv2
                || t->number == SYS_preadv2
#endif
            ) t->offset = (int64_t)(t->args[3] | (t->args[4] << 32u));
            else t->offset = fd_offset(t->pid, (int)t->args[0]);
            if (t->offset < 0) { w->reads_ok = false; reason(w, "linker-read-offset-unavailable"); }
        }
    }
    if (t->number == SYS_ptrace) reason(w, "tracee-ptrace-call-observed");
    if (t->number == SYS_unshare || t->number == SYS_setns) reason(w, "tracee-namespace-call-observed");
    /* A running peer could close/reuse a shared fd between entry/exit. We
     * retain events but never claim read closure for that case. */
}
static void linker_read_event(trace_writer *w, task *t, uint64_t bytes, int64_t offset, const char *access) {
    if (!begin_event(w, t->pid, "linker-read")) return;
    fputs(",\"path\":", w->file); json_string(w->file, t->fd_path);
    fprintf(w->file, ",\"bytes\":%" PRIu64 ",\"offset\":%" PRId64 ",\"access\":", bytes, offset);
    json_string(w->file, access); end_event(w);
}
static void observe_call_exit(trace_writer *w, task *t, const registers64 *r) {
    const int64_t result = (int64_t)r->rax;
    if (result < 0 && result >= -4095) return;
    if (t->number == SYS_mmap) {
        if ((t->args[3] & MAP_ANONYMOUS) == 0 && t->regular_fd) {
            map_event(w, t->pid, t->fd_path, (uint64_t)result, t->args[1], t->args[5],
                (unsigned)t->args[2], "mmap-syscall-exit");
            if (t->linker && (t->args[2] & PROT_READ) != 0)
                linker_read_event(w, t, t->args[1], (int64_t)t->args[5], "mmap");
        } else if ((t->args[2] & PROT_EXEC) != 0) reason(w, "anonymous-or-unresolved-executable-mapping");
    } else if (read_syscall(t->number) && t->linker && t->regular_fd && t->offset >= 0 && result > 0) {
        linker_read_event(w, t, (uint64_t)result, t->offset, t->number == SYS_read || t->number == SYS_readv ? "read" : "pread");
    } else if (t->number == SYS_mprotect && (t->args[2] & PROT_EXEC) != 0) {
        if (!snapshot_maps(w, t->pid, "mprotect-syscall-exit")) reason(w, "mprotect-maps-unavailable");
    }
}
static bool resume_task(trace_writer *w, task *t, int number) {
    if (ptrace(PTRACE_SYSCALL, t->pid, NULL, (void *)(intptr_t)number) == 0) return true;
    errno_reason(w, "ptrace-syscall-resume", errno);
    w->exec_ok = w->descendants_ok = w->reads_ok = false; return false;
}
static void kill_known(void) {
    for (size_t i = 0; i < MAX_TASKS; ++i) if (tasks[i].active) (void)kill(tasks[i].pid, SIGKILL);
}
static void observe_tree(trace_writer *w, const options *o, int64_t started) {
    const long mask = PTRACE_O_TRACESYSGOOD | PTRACE_O_TRACEFORK | PTRACE_O_TRACEVFORK |
        PTRACE_O_TRACECLONE | PTRACE_O_TRACEEXEC | PTRACE_O_TRACEEXIT | PTRACE_O_EXITKILL;
    task *root = add_task(w->root, getpid(), false);
    if (root == NULL) { reason(w, "task-buffer-overflow"); return; }
    if (ptrace(PTRACE_SETOPTIONS, w->root, NULL, (void *)(uintptr_t)mask) != 0) {
        errno_reason(w, "ptrace-setoptions", errno); (void)kill(w->root, SIGKILL); return;
    }
    w->exec_ok = w->descendants_ok = w->reads_ok = true;
    (void)resume_task(w, root, 0);
    int64_t cleanup_deadline = -1;
    while (any_active()) {
        const int64_t now = now_ms();
        if (cleanup_deadline < 0 && (cancelled || now < 0 || started < 0 || now - started >= o->timeout_ms)) {
            reason(w, cancelled ? "wrapper-cancelled" : "trace-timeout");
            w->exec_ok = w->descendants_ok = w->reads_ok = false;
            kill_known(); cleanup_deadline = now >= 0 ? now + 2000 : 0;
        }
        if (cleanup_deadline >= 0 && (now < 0 || now >= cleanup_deadline)) {
            reason(w, "trace-cleanup-incomplete"); break;
        }
        int status = 0; const pid_t pid = waitpid(-1, &status, __WALL | WNOHANG);
        if (pid == 0) { pause_briefly(); continue; }
        if (pid < 0 && errno == EINTR) continue;
        if (pid < 0) {
            errno_reason(w, "trace-wait", errno);
            w->exec_ok = w->descendants_ok = w->reads_ok = false; kill_known(); break;
        }
        task *t = find_task(pid);
        if (t == NULL) {
            reason(w, "unregistered-descendant-stop"); w->descendants_ok = false;
            t = add_task(pid, 0, true);
            if (t == NULL) { (void)kill(pid, SIGKILL); reason(w, "task-buffer-overflow"); continue; }
        }
        if (WIFEXITED(status) || WIFSIGNALED(status)) {
            emit_exit(w, pid, status); t->active = false; continue;
        }
        if (!WIFSTOPPED(status)) { reason(w, "unknown-wait-status"); continue; }
        const int signal_number = WSTOPSIG(status);
        const unsigned event = (unsigned)status >> 16u;
        if (event == PTRACE_EVENT_FORK || event == PTRACE_EVENT_VFORK || event == PTRACE_EVENT_CLONE) {
            unsigned long child = 0;
            if (ptrace(PTRACE_GETEVENTMSG, pid, NULL, &child) != 0 || child == 0 || child > INT_MAX) {
                errno_reason(w, "ptrace-child-event", errno); w->descendants_ok = false;
            } else {
                task *descendant = add_task((pid_t)child, pid, true);
                if (descendant == NULL) { reason(w, "task-buffer-overflow"); w->descendants_ok = false; (void)kill((pid_t)child, SIGKILL); }
                else {
                    descendant->linker = t->linker;
                    const bool resolution = pid == w->root && !primary_exec_seen && resolution_child == 0;
                    if (resolution) resolution_child = (pid_t)child;
                    if (begin_event(w, (pid_t)child, "process")) {
                        fprintf(w->file, ",\"parentPid\":%ld,\"purpose\":", (long)pid);
                        json_string(w->file, resolution ? "diagnostic-resolution" : "fixture-descendant"); end_event(w);
                    }
                    if (event == PTRACE_EVENT_CLONE) {
                        w->reads_ok = false; reason(w, "shared-fd-concurrency-not-serialized");
                    }
                }
            }
            (void)resume_task(w, t, 0); continue;
        }
        if (event == PTRACE_EVENT_EXEC) {
            unsigned long previous = 0;
            if (ptrace(PTRACE_GETEVENTMSG, pid, NULL, &previous) != 0 || (previous != 0 && previous != (unsigned long)pid)) {
                w->descendants_ok = false; reason(w, "exec-thread-identity-change");
                t->syscalls_ok = false; w->reads_ok = false;
                if (previous > 0 && previous <= INT_MAX && previous != (unsigned long)pid) {
                    task *former = find_task((pid_t)previous);
                    if (former != NULL) former->active = false;
                }
            }
            if (!observe_exec(w, t)) { w->exec_ok = false; reason(w, "exec-path-or-argv-unavailable"); }
            if (!snapshot_maps(w, pid, "stopped-exec")) reason(w, "initial-exec-maps-unavailable");
            (void)resume_task(w, t, 0); continue;
        }
        if (event == PTRACE_EVENT_EXIT) { (void)resume_task(w, t, 0); continue; }
        if (event != 0) {
            reason(w, "unsupported-ptrace-event"); w->exec_ok = w->descendants_ok = w->reads_ok = false;
            (void)resume_task(w, t, 0); continue;
        }
        if (t->newborn && signal_number == SIGSTOP) {
            t->newborn = false; t->in_call = false;
            if (!snapshot_maps(w, pid, "stopped-fork-inheritance")) reason(w, "fork-inherited-maps-unavailable");
            (void)resume_task(w, t, 0); continue;
        }
        if (signal_number == (SIGTRAP | 0x80)) {
            registers64 registers;
            if (!t->syscalls_ok) {
                /* Keep process/exec/map snapshots, but never invent syscall
                 * pairs after an observed phase or register-read failure. */
            } else if (!get_registers(pid, &registers)) {
                errno_reason(w, "ptrace-registers", errno); w->exec_ok = w->reads_ok = false;
                t->syscalls_ok = false;
            } else if (t->initial_syscall_stop && (int64_t)registers.rax != -ENOSYS) {
                /* Root SIGSTOP and the inherited fork stop can occur inside
                 * a syscall entered before observation began. Its return has
                 * no recorded entry, so discard only this initial return. */
                t->initial_syscall_stop = false;
            } else if (!t->in_call) {
                t->initial_syscall_stop = false;
                if ((int64_t)registers.rax != -ENOSYS) {
                    reason(w, "syscall-entry-phase-unavailable"); w->reads_ok = false;
                    t->syscalls_ok = false;
                } else {
                    observe_call_entry(w, t, &registers); t->in_call = true;
                }
            } else {
                observe_call_exit(w, t, &registers); t->in_call = false;
            }
            (void)resume_task(w, t, 0); continue;
        }
        /* Deliver genuine application signals unchanged. No policy bypass or
         * swallowed SIGSEGV/SIGSYS; unsupported group stops remain explicit. */
        if (signal_number == SIGSTOP) { reason(w, "unexpected-group-stop"); w->descendants_ok = false; }
        (void)resume_task(w, t, signal_number);
    }
    if (!primary_exec_seen) { w->exec_ok = false; reason(w, "driver-exec-unobserved"); }
}
static int diagnostic_resolution(void) {
    const char *const libraries[] = {"libc.so", "libm.so", "libdl.so", "liblog.so"};
    void *handles[5] = {0}; int result = 0;
    for (size_t i = 0; i < 4u; ++i) {
        handles[i] = dlopen(libraries[i], RTLD_NOW | RTLD_LOCAL);
        if (handles[i] == NULL) result = 1;
    }
    char path[PATH_CAP];
    if (!read_link("/proc/self/exe", path)) result = 1;
    else {
        char *name = strrchr(path, '/');
        if (name == NULL || (size_t)(name + 1 - path) + strlen("libc++_shared.so") >= sizeof(path)) result = 1;
        else {
            strcpy(name + 1, "libc++_shared.so");
            handles[4] = dlopen(path, RTLD_NOW | RTLD_LOCAL);
            if (handles[4] == NULL) result = 1;
        }
    }
    for (size_t i = 0; i < 5u; ++i) if (handles[i] != NULL) dlclose(handles[i]);
    return result;
}
#endif

#if defined(__x86_64__)
static void exec_driver(const options *o) {
    char *const arguments[] = {(char *)o->driver, "--qfli-request", (char *)o->request, NULL};
    execv(o->driver, arguments);
    (void)dprintf(STDERR_FILENO, "Gate D: driver exec failed: errno=%d\n", errno);
    _exit(126);
}
#endif
static void cleanup_owned(trace_writer *w) {
#if defined(__x86_64__)
    kill_known();
#endif
    if (!w->root_exited) (void)kill(w->root, SIGKILL);
    const int64_t started = now_ms();
    /* Reap every owned waitable tracee, including a task that did not fit in
     * the bounded registry. Every ptrace stop must be resumed to deliver kill.
     * A finite iteration cap also bounds cleanup if the clock becomes unreadable. */
    for (unsigned turn = 0; turn < 2000u; ++turn) {
        int status = 0;
        const pid_t pid = waitpid(-1, &status, WNOHANG | __WALL);
        if (pid < 0 && errno == ECHILD) return;
        if (pid < 0 && errno != EINTR) {
            errno_reason(w, "cleanup-wait", errno); break;
        }
        if (pid > 0) {
            if (WIFEXITED(status) || WIFSIGNALED(status)) {
                emit_exit(w, pid, status);
#if defined(__x86_64__)
                task *t = find_task(pid);
                if (t != NULL) t->active = false;
#endif
            } else if (WIFSTOPPED(status)) {
                (void)kill(pid, SIGKILL);
                (void)ptrace(PTRACE_CONT, pid, NULL, (void *)(intptr_t)SIGKILL);
            }
        }
        const int64_t now = now_ms();
        if (now < 0 || started < 0 || now - started >= 2000) break;
        if (pid <= 0) pause_briefly();
    }
    reason(w, "trace-cleanup-incomplete");
    w->exec_ok = w->descendants_ok = w->reads_ok = false;
}
static bool regular_owned_request(const options *o) {
    const int fd = secure_open(o->request, O_RDONLY, true);
    if (fd < 0) return false;
    struct stat status;
    const bool valid = fstat(fd, &status) == 0 && S_ISREG(status.st_mode) &&
        status.st_uid == geteuid() && (status.st_mode & 0777u) == 0600u;
    close(fd); return valid;
}
int main(int argc, char **argv) {
    options o;
    if (!parse_options(argc, argv, &o) || !regular_owned_request(&o)) {
        fputs("Gate D: invalid wrapper arguments or private request\n", stderr); return 2;
    }
    const int driver = secure_open(o.driver, O_RDONLY, false);
    struct stat installed;
    if (driver < 0 || fstat(driver, &installed) != 0 || !S_ISREG(installed.st_mode) ||
        (installed.st_mode & 0222u) != 0 || (installed.st_mode & 0111u) == 0) {
        if (driver >= 0) close(driver);
        fputs("Gate D: installed PIE unavailable\n", stderr); return 2;
    }
    close(driver);
    const int trace_fd = secure_open(o.trace, O_WRONLY | O_CREAT | O_EXCL, true);
    if (trace_fd < 0) { fputs("Gate D: fresh private trace unavailable\n", stderr); return 2; }
    trace_writer writer = {.file = fdopen(trace_fd, "w"), .recording = true,
        .reasons = {"dlopen-load-events-unavailable"}, .reason_count = 1u,
        .uid = -1, .api = read_api(), .page_size = 0, .root_code = 125};
    if (writer.file == NULL) { close(trace_fd); return 2; }
    const int out = secure_open(o.out, O_WRONLY | O_CREAT | O_EXCL, true);
    const int err = secure_open(o.err, O_WRONLY | O_CREAT | O_EXCL, true);
    if (out < 0 || err < 0) {
        reason(&writer, "fresh-driver-output-unavailable"); begin_trace(&writer, &o);
        if (out >= 0) close(out);
        if (err >= 0) close(err);
        return finish_trace(&writer) ? 3 : 4;
    }
    struct sigaction action; memset(&action, 0, sizeof(action));
    sigemptyset(&action.sa_mask); action.sa_handler = cancel_trace;
    if (sigaction(SIGTERM, &action, NULL) != 0 || sigaction(SIGINT, &action, NULL) != 0) {
        reason(&writer, "wrapper-signal-handler-unavailable");
        begin_trace(&writer, &o); close(out); close(err); return finish_trace(&writer) ? 3 : 4;
    }
    action.sa_handler = SIG_DFL;
    if (sigaction(SIGCHLD, &action, NULL) != 0) {
        reason(&writer, "wrapper-child-reaping-unavailable");
        begin_trace(&writer, &o); close(out); close(err); return finish_trace(&writer) ? 3 : 4;
    }
    int setup[2];
    if (pipe2(setup, O_CLOEXEC | O_NONBLOCK) != 0) {
        errno_reason(&writer, "setup-pipe", errno); begin_trace(&writer, &o);
        close(out); close(err); return finish_trace(&writer) ? 3 : 4;
    }
    const pid_t parent = getpid();
    writer.root = fork();
    if (writer.root == 0) {
        close(setup[0]); close(trace_fd);
        if (prctl(PR_SET_PDEATHSIG, SIGKILL) != 0 || getppid() != parent ||
            dup2(out, STDOUT_FILENO) < 0 || dup2(err, STDERR_FILENO) < 0) _exit(126);
        close(out); close(err);
        action.sa_handler = SIG_DFL;
        (void)sigaction(SIGTERM, &action, NULL); (void)sigaction(SIGINT, &action, NULL);
#if defined(__x86_64__)
        if (ptrace(PTRACE_TRACEME, 0, NULL, NULL) != 0) {
            const int error = errno; (void)write(setup[1], &error, sizeof(error));
            _exit(126);
        }
        const int success = 0; (void)write(setup[1], &success, sizeof(success)); close(setup[1]);
        raise(SIGSTOP);
        const pid_t helper = fork();
        if (helper == 0) _exit(diagnostic_resolution());
        if (helper > 0) {
            int status = 0;
            while (waitpid(helper, &status, 0) < 0 && errno == EINTR) {}
        }
#else
        const int unsupported = ENOTSUP; (void)write(setup[1], &unsupported, sizeof(unsupported)); close(setup[1]);
        _exit(126);
#endif
#if defined(__x86_64__)
        exec_driver(&o);
#endif
    }
    close(setup[1]); close(out); close(err);
    if (writer.root < 0) {
        errno_reason(&writer, "driver-fork", errno); close(setup[0]); begin_trace(&writer, &o);
        return finish_trace(&writer) ? 3 : 4;
    }
    const int64_t started = now_ms();
    int status = 0; bool stopped = false, finished = false; int setup_error = INT_MIN;
    while (!cancelled) {
        if (setup_error == INT_MIN) {
            int error = 0; const ssize_t count = read(setup[0], &error, sizeof(error));
            if (count == (ssize_t)sizeof(error)) setup_error = error;
            else if (count < 0 && errno != EAGAIN && errno != EINTR) {
                errno_reason(&writer, "setup-pipe-read", errno); break;
            }
        }
        const pid_t got = waitpid(writer.root, &status, WNOHANG | WUNTRACED);
        if (got == writer.root) {
            stopped = WIFSTOPPED(status); finished = WIFEXITED(status) || WIFSIGNALED(status); break;
        }
        if (got < 0 && errno != EINTR) { errno_reason(&writer, "initial-wait", errno); break; }
        const int64_t now = now_ms();
        if (now < 0 || started < 0 || now - started >= o.timeout_ms) { reason(&writer, "initial-trace-timeout"); break; }
        pause_briefly();
    }
    /* A stop can become waitable after the preceding nonblocking pipe read.
     * The child writes its result before raising SIGSTOP, so collect that
     * result before classifying the observer as unavailable. */
    while (setup_error == INT_MIN && !cancelled) {
        int error = 0;
        const ssize_t count = read(setup[0], &error, sizeof(error));
        if (count == (ssize_t)sizeof(error)) { setup_error = error; break; }
        if (count == 0 || (count > 0 && count != (ssize_t)sizeof(error))) {
            setup_error = EPROTO; break;
        }
        if (count < 0 && errno != EAGAIN && errno != EINTR) { setup_error = errno; break; }
        const int64_t now = now_ms();
        if (now < 0 || started < 0 || now - started >= o.timeout_ms) { setup_error = ETIMEDOUT; break; }
        pause_briefly();
    }
    close(setup[0]);
    if (stopped) observe_identity(&writer, writer.root);
    else reason(&writer, "stopped-process-identity-unavailable");
    begin_trace(&writer, &o);
    if (setup_error != 0) errno_reason(&writer, "ptrace-traceme-unavailable", setup_error == INT_MIN ? ECANCELED : setup_error);
#if defined(__x86_64__)
    if (stopped && setup_error == 0 && WSTOPSIG(status) == SIGSTOP) observe_tree(&writer, &o, started);
    else if (finished) emit_exit(&writer, writer.root, status);
    else (void)kill(writer.root, SIGKILL);
#else
    reason(&writer, "trace-architecture-unsupported-static-only");
    if (finished) emit_exit(&writer, writer.root, status);
    else (void)kill(writer.root, SIGKILL);
#endif
    cleanup_owned(&writer);
    return finish_trace(&writer) ? 3 : 4;
}
