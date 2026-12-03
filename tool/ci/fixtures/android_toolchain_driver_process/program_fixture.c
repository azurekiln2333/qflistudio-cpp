#define _GNU_SOURCE 1

#include <errno.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/types.h>
#include <unistd.h>

static void print_hex(const unsigned char *bytes, size_t length) {
    static const char digits[] = "0123456789abcdef";
    for (size_t i = 0; i < length; ++i) {
        const char pair[2] = {digits[bytes[i] >> 4], digits[bytes[i] & 0x0f]};
        (void)write(STDOUT_FILENO, pair, sizeof(pair));
    }
}

static void mark_main_ran(void) {
    FILE *marker = fopen(".qfli-user-main-ran", "wb");
    if (marker != NULL) {
        (void)fputs("ran\n", marker);
        (void)fclose(marker);
    }
}

static void print_arguments(int argc, char **argv) {
    for (int index = 0; index < argc; ++index) {
        char prefix[32];
        const int length = snprintf(prefix, sizeof(prefix), "argv[%d]=", index);
        if (length > 0) (void)write(STDOUT_FILENO, prefix, (size_t)length);
        print_hex((const unsigned char *)argv[index], strlen(argv[index]));
        (void)write(STDOUT_FILENO, "\n", 1u);
    }
}

static int echo_stdin(void) {
    unsigned char bytes[1048576];
    size_t count = 0u;
    while (count < sizeof(bytes)) {
        const ssize_t amount = read(STDIN_FILENO, bytes + count, sizeof(bytes) - count);
        if (amount < 0 && errno == EINTR) continue;
        if (amount < 0) return 31;
        if (amount == 0) break;
        count += (size_t)amount;
    }
    char prefix[48];
    const int length = snprintf(prefix, sizeof(prefix), "stdin-bytes=%zu hex=", count);
    if (length > 0) (void)write(STDOUT_FILENO, prefix, (size_t)length);
    print_hex(bytes, count);
    (void)write(STDOUT_FILENO, "\n", 1u);
    return 0;
}

static void write_output_fixture(void) {
    static const unsigned char stdout_bytes[] = {
        'A', 0xe2, 0x82, 0xac, '\r', '\n', '\n', 0xff, 'Z'
    };
    static const unsigned char stderr_bytes[] = {
        'E', '\n', '\\', '"', 0xf0, 0x9f, 0x99, 0x82
    };
    for (size_t i = 0; i < sizeof(stdout_bytes); ++i) {
        (void)write(STDOUT_FILENO, stdout_bytes + i, 1u);
        (void)usleep(1000u);
    }
    for (size_t i = 0; i < sizeof(stderr_bytes); ++i) {
        (void)write(STDERR_FILENO, stderr_bytes + i, 1u);
        (void)usleep(1000u);
    }
}

static void emit_large_output(void) {
    unsigned char bytes[4096];
    memset(bytes, 'x', sizeof(bytes));
    for (unsigned int index = 0; index < 64u; ++index) {
        (void)write(STDOUT_FILENO, bytes, sizeof(bytes));
        (void)write(STDERR_FILENO, bytes, sizeof(bytes));
    }
}

static int leave_grandchild(void) {
    const pid_t child = fork();
    if (child < 0) return 32;
    if (child == 0) {
        (void)signal(SIGTERM, SIG_IGN);
        dprintf(STDOUT_FILENO, "grandchild-pid=%ld pgid=%ld\n",
                (long)getpid(), (long)getpgrp());
        for (;;) pause();
    }
    dprintf(STDOUT_FILENO, "leader-pid=%ld pgid=%ld\n",
            (long)getpid(), (long)getpgrp());
    return 0;
}

int main(int argc, char **argv) {
    mark_main_ran();
    dprintf(STDERR_FILENO, "program-pid=%ld pgid=%ld\n",
            (long)getpid(), (long)getpgrp());
    if (argc > 1 && strcmp(argv[1], "echo-argv") == 0) {
        print_arguments(argc, argv);
        return 0;
    }
    if (argc > 1 && strcmp(argv[1], "echo-both") == 0) {
        print_arguments(argc, argv);
        return echo_stdin();
    }
    if (argc > 1 && strcmp(argv[1], "echo-stdin") == 0) return echo_stdin();
    if (argc > 1 && strcmp(argv[1], "output-fixture") == 0) {
        write_output_fixture();
        return 0;
    }
    if (argc > 1 && strcmp(argv[1], "large-output") == 0) {
        emit_large_output();
        return 0;
    }
    if (argc > 1 && strcmp(argv[1], "leave-grandchild") == 0) return leave_grandchild();
    if (argc > 1 && strcmp(argv[1], "wait") == 0)
        for (;;) pause();
    if (argc > 2 && strcmp(argv[1], "exit") == 0) return atoi(argv[2]);
    print_arguments(argc, argv);
    return 0;
}
