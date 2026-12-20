/* Gate D mapped variant ONLY. The real compiler still reads the original
 * sysroot member paths; Java replaces exactly these five members with links.
 * No ELF/header/script/archive bytes or compile/link arguments are rewritten. */
#define _GNU_SOURCE
#include "android-toolchain-driver-private.h"
#include <errno.h>
#include <fcntl.h>
#include <stdbool.h>
#include <stdio.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

int __real_qfli_driver_open_relative(int root, const char *path, int flags);

static const char *const original_names[] = {
    "crtbegin_so.o", "crtend_so.o", "libc.so", "libm.so", "libdl.so"
};
static const char *const installed_names[] = {
    "libqfli_link_crtbegin.so", "libqfli_link_crtend.so",
    "libqfli_link_stub_libc.so", "libqfli_link_stub_libm.so",
    "libqfli_link_stub_libdl.so"
};

int __wrap_qfli_driver_open_relative(int root, const char *path, int flags) {
    int result = __real_qfli_driver_open_relative(root, path, flags);
    if (result >= 0 || errno != ELOOP || flags != O_RDONLY) return result;
    const char *triple = strcmp(qfli_toolchain_request_compiled_abi(), "arm64-v8a") == 0
        ? "aarch64-linux-android" : "x86_64-linux-android";
    size_t index;
    for (index = 0; index < 5u; ++index) {
        char expected[256];
        const int count = snprintf(expected, sizeof(expected),
            "sysroot/usr/lib/%s/21/%s", triple, original_names[index]);
        if (count > 0 && (size_t)count < sizeof(expected) && strcmp(expected, path) == 0) break;
    }
    if (index == 5u) return -1;
    char self[4096];
    const ssize_t count = readlink("/proc/self/exe", self, sizeof(self) - 1u);
    if (count <= 0 || (size_t)count >= sizeof(self) - 1u) return -1;
    self[count] = '\0';
    char *name = strrchr(self, '/');
    if (name == NULL || strcmp(name + 1, "libqfli_gate_d_mapped.so") != 0) return -1;
    *name = '\0';
    char installed[4096];
    if (!qfli_driver_join(installed, sizeof(installed), self, installed_names[index])) return -1;
    char target[4096];
    const ssize_t length = readlinkat(root, path, target, sizeof(target) - 1u);
    if (length <= 0 || (size_t)length >= sizeof(target) - 1u) return -1;
    target[length] = '\0';
    if (strcmp(target, installed) != 0) { errno = EPERM; return -1; }
    /* Open the original parent with the unchanged no-follow walker. Thus no
     * intermediate symlink can redirect the one explicitly allowed leaf. */
    char parent[4096];
    if (strlen(path) >= sizeof(parent)) return -1;
    strcpy(parent, path);
    char *leaf = strrchr(parent, '/');
    if (leaf == NULL) return -1;
    *leaf++ = '\0';
    const int parent_fd = __real_qfli_driver_open_relative(root, parent, O_RDONLY | O_DIRECTORY);
    const int installed_fd = qfli_driver_open_absolute(installed, O_RDONLY);
    if (parent_fd < 0 || installed_fd < 0) {
        if (parent_fd >= 0) close(parent_fd);
        if (installed_fd >= 0) close(installed_fd);
        return -1;
    }
    result = openat(parent_fd, leaf, O_RDONLY | O_CLOEXEC | O_NONBLOCK);
    struct stat expected, actual;
    const bool valid = result >= 0 && fstat(installed_fd, &expected) == 0 &&
        fstat(result, &actual) == 0 && S_ISREG(expected.st_mode) && S_ISREG(actual.st_mode) &&
        expected.st_dev == actual.st_dev && expected.st_ino == actual.st_ino &&
        expected.st_size == actual.st_size && (actual.st_mode & 0222u) == 0;
    close(parent_fd);
    close(installed_fd);
    if (!valid) {
        if (result >= 0) close(result);
        errno = EPERM;
        return -1;
    }
    return result;
}
