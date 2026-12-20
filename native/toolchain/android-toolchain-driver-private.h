#ifndef QFLI_ANDROID_TOOLCHAIN_DRIVER_PRIVATE_H
#define QFLI_ANDROID_TOOLCHAIN_DRIVER_PRIVATE_H

#include "android-toolchain-request.h"
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <sys/stat.h>

/* Build-time owner policy, not new request, environment, or manifest fields.
 * The producer must declare these exact limits; Next enforces any smaller
 * effective package limits before spawn. Transport budgets stay in events.h. */
#define QFLI_DRIVER_STDIN_BYTES 1048576u
#define QFLI_DRIVER_RETAINED_BYTES 131072u
#define QFLI_DRIVER_ARTIFACT_BYTES 33554432u
#define QFLI_DRIVER_ARTIFACT_FILES 1u
#define QFLI_DRIVER_SNAPSHOT_BYTES 33554432u
#define QFLI_DRIVER_SNAPSHOT_FILES 4096u
#define QFLI_DRIVER_SNAPSHOT_DEPTH 64u
#define QFLI_DRIVER_PATH_CAPACITY 8192u

/* Fixed same-build package layout from package-android-llvm.ps1 and the
 * application's AndroidToolchain, never selected by caller data or env. */
#define QFLI_DRIVER_CLANG "libqfli_clang.so"
#define QFLI_DRIVER_LLD "libqfli-ld.lld-.so"
#define QFLI_DRIVER_RESOURCES "lib/clang/15.0.7"
#define QFLI_DRIVER_API "21"

/* Directory walks require only search access to ancestors and never follow
 * links. Returned descriptors carry CLOEXEC. No weak platform fallback. */
int qfli_driver_open_absolute(const char *path, int flags);
int qfli_driver_open_relative(int root, const char *path, int flags);
bool qfli_driver_join(char *output, size_t capacity,
                       const char *root, const char *relative);
bool qfli_driver_same_file(const struct stat *left, const struct stat *right);
bool qfli_driver_hash_fd(int fd, uint64_t maximum, char hex[65], uint64_t *size);
bool qfli_driver_verify_pie(int fd, const char *abi);
bool qfli_driver_verify_shared(int fd, const char *abi);

typedef struct {
    char path[QFLI_TOOLCHAIN_REQUEST_MAX_ENTRY_BYTES + 1u];
    struct stat identity;
    char sha256[65];
} qfli_driver_snapshot_file;

typedef struct {
    qfli_driver_snapshot_file *files;
    size_t count;
    uint64_t bytes;
} qfli_driver_snapshot;

bool qfli_driver_snapshot_read(int root, qfli_driver_snapshot *snapshot);
bool qfli_driver_snapshot_equal(const qfli_driver_snapshot *left,
                                 const qfli_driver_snapshot *right);
bool qfli_driver_snapshot_copy(int source_root, int destination_root,
                               const qfli_driver_snapshot *snapshot);
void qfli_driver_snapshot_destroy(qfli_driver_snapshot *snapshot);
bool qfli_driver_remove_tree(int parent, const char *name);

#endif
