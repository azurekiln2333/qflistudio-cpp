#ifndef QFLI_GATE_D_LOAD_OBSERVER_H
#define QFLI_GATE_D_LOAD_OBSERVER_H

#include <stdbool.h>
#include <stdint.h>
#include <sys/types.h>

/* Evidence from one stopped tracee's actual interpreter. This is not an NDK
 * loader API and never loads or changes the interpreter. */
typedef struct {
    char path[4096];
    uint64_t load_bias, size, inode;
    uint32_t device_major, device_minor;
    char build_id[129];
    char sha256[65];
    uint64_t addresses[2];
} gate_d_linker;

/* addresses: __loader_dlopen, __loader_android_dlopen_ext, in that order.
 * On failure out is empty and error is a terminated, bounded reason. */
bool gate_d_resolve_linker(pid_t tid, gate_d_linker *out, char error[160]);

#endif
