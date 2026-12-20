#ifndef QFLI_ANDROID_TOOLCHAIN_DRIVER_SHA256_H
#define QFLI_ANDROID_TOOLCHAIN_DRIVER_SHA256_H

#include <stddef.h>
#include <stdint.h>

/* Private streaming SHA-256 for descriptor-bound snapshot/output checks.
 * This is not a protocol, manifest, or installed-package identity API. */
typedef struct {
    uint32_t state[8];
    uint64_t bytes;
    unsigned char block[64];
    size_t used;
} qfli_driver_sha256;

void qfli_driver_sha256_init(qfli_driver_sha256 *hash);
void qfli_driver_sha256_update(qfli_driver_sha256 *hash,
                               const unsigned char *bytes, size_t length);
void qfli_driver_sha256_final(qfli_driver_sha256 *hash,
                              unsigned char digest[32]);
void qfli_driver_sha256_hex(const unsigned char digest[32], char text[65]);

#endif
