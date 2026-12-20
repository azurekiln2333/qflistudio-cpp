#define _GNU_SOURCE 1

#include <errno.h>
#include <fcntl.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/wait.h>
#include <unistd.h>

#ifndef QFLI_FIXTURE_ROLE
#define QFLI_FIXTURE_ROLE 1
#endif
#ifndef QFLI_FIXTURE_HOST_CC
#define QFLI_FIXTURE_HOST_CC "/usr/bin/gcc"
#endif
#ifndef QFLI_FIXTURE_HOST_TOOL_PREFIX
#define QFLI_FIXTURE_HOST_TOOL_PREFIX "/usr/bin/"
#endif

#if QFLI_FIXTURE_ROLE != 4
static void record_invocation(int argc, char **argv) {
    char executable[4096];
    const ssize_t executable_length = readlink("/proc/self/exe", executable,
                                               sizeof(executable) - 1u);
    if (executable_length <= 0 || (size_t)executable_length >= sizeof(executable)) return;
    executable[executable_length] = '\0';
    const char *slash = strrchr(executable, '/');
    if (slash == NULL) return;
    char path[4096];
    const size_t directory_length = (size_t)(slash - executable);
    if (directory_length + sizeof("/.fixture-role-1.log") > sizeof(path)) return;
    memcpy(path, executable, directory_length);
    const int length = snprintf(path + directory_length, sizeof(path) - directory_length,
                                "/.fixture-role-%d.log", QFLI_FIXTURE_ROLE);
    if (length < 0 || (size_t)length >= sizeof(path) - directory_length) return;
    const int fd = open(path, O_WRONLY | O_CREAT | O_APPEND | O_CLOEXEC, 0600);
    if (fd < 0) return;
    dprintf(fd, "pid=%ld pgid=%ld argc=%d\n", (long)getpid(), (long)getpgrp(), argc);
    for (int index = 0; index < argc; ++index) {
        dprintf(fd, "arg[%d]=", index);
        const unsigned char *bytes = (const unsigned char *)argv[index];
        for (size_t offset = 0; bytes[offset] != '\0'; ++offset)
            dprintf(fd, "%02x", bytes[offset]);
        (void)write(fd, "\n", 1u);
    }
    (void)close(fd);
}
#endif

#if QFLI_FIXTURE_ROLE == 4
int qfli_fixture_runtime_anchor(void) { return 0; }
#elif QFLI_FIXTURE_ROLE == 1
static const char *value_after(int argc, char **argv, const char *prefix) {
    const size_t length = strlen(prefix);
    for (int i = 1; i < argc; ++i)
        if (strncmp(argv[i], prefix, length) == 0) return argv[i] + length;
    return NULL;
}

static const char *source_argument(int argc, char **argv) {
    for (int i = 1; i < argc; ++i) {
        const char *dot = strrchr(argv[i], '.');
        if (dot != NULL && (strcmp(dot, ".c") == 0 || strcmp(dot, ".cc") == 0 ||
                            strcmp(dot, ".cpp") == 0 || strcmp(dot, ".cxx") == 0))
            return argv[i];
    }
    return NULL;
}

static const char *object_argument(int argc, char **argv) {
    for (int i = 1; i < argc; ++i) {
        const char *dot = strrchr(argv[i], '.');
        if (dot != NULL && strcmp(dot, ".o") == 0) return argv[i];
    }
    return NULL;
}

static bool read_source(const char *path, char *buffer, size_t capacity) {
    if (path == NULL || capacity == 0u) return false;
    FILE *file = fopen(path, "rb");
    if (file == NULL) return false;
    const size_t length = fread(buffer, 1u, capacity - 1u, file);
    const bool ok = !ferror(file);
    if (fclose(file) != 0) return false;
    buffer[length] = '\0';
    return ok;
}

static int invoke_host_compiler(const char *source, const char *object,
                                const char *output, bool link) {
    const pid_t child = fork();
    if (child < 0) return 97;
    if (child == 0) {
        dprintf(STDERR_FILENO, "fixture-host-compiler-child pid=%ld pgid=%ld\n",
                (long)getpid(), (long)getpgrp());
        if (link) {
            char *const arguments[] = {(char *)QFLI_FIXTURE_HOST_CC,
                "-B", (char *)QFLI_FIXTURE_HOST_TOOL_PREFIX, "-shared",
                "-Wl,-z,defs", "-Wl,-z,max-page-size=16384,-z,common-page-size=16384",
                (char *)object, "-o", (char *)output, NULL};
            execv(QFLI_FIXTURE_HOST_CC, arguments);
        } else {
            char *const arguments[] = {(char *)QFLI_FIXTURE_HOST_CC,
                "-B", (char *)QFLI_FIXTURE_HOST_TOOL_PREFIX, "-std=gnu17",
                "-fPIC", "-c", (char *)source, "-o", (char *)output, NULL};
            execv(QFLI_FIXTURE_HOST_CC, arguments);
        }
        _exit(98);
    }
    int status = 0;
    while (waitpid(child, &status, 0) < 0) {
        if (errno == EINTR) continue;
        return 99;
    }
    if (WIFEXITED(status)) return WEXITSTATUS(status);
    return 100;
}

static int run_fake_clang(int argc, char **argv) {
    record_invocation(argc, argv);
    const char *output = value_after(argc, argv, "-o=");
    bool link = false;
    for (int i = 1; i < argc; ++i) {
        if (output == NULL && strcmp(argv[i], "-o") == 0 && i + 1 < argc) output = argv[i + 1];
        if (strcmp(argv[i], "-shared") == 0) link = true;
    }
    const char *source_path = source_argument(argc, argv);
    const char *object_path = object_argument(argc, argv);
    char source[65536];
    const bool source_ok = read_source(source_path, source, sizeof(source));
    fprintf(stderr, "fixture-clang phase=%s pgid=%ld\n", link ? "link" : "compile",
            (long)getpgrp());
    if (output == NULL || (source_path != NULL && !source_ok)) return 91;
    if (source_ok && strstr(source, "QFLI_FIXTURE_COMPILER_FAIL") != NULL) {
        fputs("fixture compiler failure\n", stderr);
        return 23;
    }
    if (source_ok && strstr(source, "QFLI_FIXTURE_COMPILER_WAIT") != NULL)
        for (;;) pause();
    if (link && object_path == NULL) return 94;
    if (!link && source_path == NULL) return 95;
    if (link) {
        const char *linker = value_after(argc, argv, "--ld-path=");
        if (linker == NULL) return 96;
        char *linker_arguments[argc + 1];
        size_t used = 0u;
        linker_arguments[used++] = (char *)linker;
        for (int index = 1; index < argc; ++index) {
            if (strncmp(argv[index], "--ld-path=", 10u) != 0)
                linker_arguments[used++] = argv[index];
        }
        linker_arguments[used] = NULL;
        execv(linker, linker_arguments);
        return 97;
    }
    return invoke_host_compiler(source_path, object_path, output, link);
}

int main(int argc, char **argv) { return run_fake_clang(argc, argv); }
#elif QFLI_FIXTURE_ROLE == 2
static int invoke_host_linker(const char *object, const char *output) {
    const pid_t child = fork();
    if (child < 0) return 97;
    if (child == 0) {
        dprintf(STDERR_FILENO, "fixture-host-linker-child pid=%ld pgid=%ld\n",
                (long)getpid(), (long)getpgrp());
        char *const arguments[] = {(char *)QFLI_FIXTURE_HOST_CC,
            "-B", (char *)QFLI_FIXTURE_HOST_TOOL_PREFIX, "-shared",
            "-Wl,-z,defs", "-Wl,-z,max-page-size=16384,-z,common-page-size=16384",
            (char *)object, "-o", (char *)output, NULL};
        execv(QFLI_FIXTURE_HOST_CC, arguments);
        _exit(98);
    }
    int status = 0;
    while (waitpid(child, &status, 0) < 0) {
        if (errno == EINTR) continue;
        return 99;
    }
    if (WIFEXITED(status)) return WEXITSTATUS(status);
    return 100;
}

static const char *linker_object_argument(int argc, char **argv) {
    for (int index = 1; index < argc; ++index) {
        const char *dot = strrchr(argv[index], '.');
        if (dot != NULL && strcmp(dot, ".o") == 0) return argv[index];
    }
    return NULL;
}

static int run_fake_linker(int argc, char **argv) {
    record_invocation(argc, argv);
    const char *output = NULL;
    const char *object = linker_object_argument(argc, argv);
    for (int index = 1; index < argc; ++index) {
        if (strcmp(argv[index], "-o") == 0 && index + 1 < argc)
            output = argv[index + 1];
    }
    if (output == NULL || object == NULL) return 94;
    fputs("fixture-linker\n", stderr);
    return invoke_host_linker(object, output);
}

int main(int argc, char **argv) { return run_fake_linker(argc, argv); }
#else
int main(int argc, char **argv) {
    record_invocation(argc, argv);
    return 0;
}
#endif
