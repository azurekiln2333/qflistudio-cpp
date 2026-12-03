#include "android-toolchain-driver-sha256.h"

#include <string.h>

/* FIPS 180-4 SHA-256 compression. No external crypto or platform ABI is added. */
static uint32_t rotate(uint32_t value, unsigned count) {
    return (value >> count) | (value << (32u - count));
}

static void compress(qfli_driver_sha256 *hash, const unsigned char block[64]) {
    static const uint32_t k[64] = {
        0x428a2f98u, 0x71374491u, 0xb5c0fbcfu, 0xe9b5dba5u,
        0x3956c25bu, 0x59f111f1u, 0x923f82a4u, 0xab1c5ed5u,
        0xd807aa98u, 0x12835b01u, 0x243185beu, 0x550c7dc3u,
        0x72be5d74u, 0x80deb1feu, 0x9bdc06a7u, 0xc19bf174u,
        0xe49b69c1u, 0xefbe4786u, 0x0fc19dc6u, 0x240ca1ccu,
        0x2de92c6fu, 0x4a7484aau, 0x5cb0a9dcu, 0x76f988dau,
        0x983e5152u, 0xa831c66du, 0xb00327c8u, 0xbf597fc7u,
        0xc6e00bf3u, 0xd5a79147u, 0x06ca6351u, 0x14292967u,
        0x27b70a85u, 0x2e1b2138u, 0x4d2c6dfcu, 0x53380d13u,
        0x650a7354u, 0x766a0abbu, 0x81c2c92eu, 0x92722c85u,
        0xa2bfe8a1u, 0xa81a664bu, 0xc24b8b70u, 0xc76c51a3u,
        0xd192e819u, 0xd6990624u, 0xf40e3585u, 0x106aa070u,
        0x19a4c116u, 0x1e376c08u, 0x2748774cu, 0x34b0bcb5u,
        0x391c0cb3u, 0x4ed8aa4au, 0x5b9cca4fu, 0x682e6ff3u,
        0x748f82eeu, 0x78a5636fu, 0x84c87814u, 0x8cc70208u,
        0x90befffau, 0xa4506cebu, 0xbef9a3f7u, 0xc67178f2u
    };
    uint32_t w[64];
    for (size_t i = 0; i < 16u; ++i) {
        w[i] = (uint32_t)block[i * 4u] << 24u |
               (uint32_t)block[i * 4u + 1u] << 16u |
               (uint32_t)block[i * 4u + 2u] << 8u |
               (uint32_t)block[i * 4u + 3u];
    }
    for (size_t i = 16u; i < 64u; ++i) {
        const uint32_t s0 = rotate(w[i - 15u], 7u) ^
                            rotate(w[i - 15u], 18u) ^ (w[i - 15u] >> 3u);
        const uint32_t s1 = rotate(w[i - 2u], 17u) ^
                            rotate(w[i - 2u], 19u) ^ (w[i - 2u] >> 10u);
        w[i] = w[i - 16u] + s0 + w[i - 7u] + s1;
    }
    uint32_t a = hash->state[0], b = hash->state[1];
    uint32_t c = hash->state[2], d = hash->state[3];
    uint32_t e = hash->state[4], f = hash->state[5];
    uint32_t g = hash->state[6], h = hash->state[7];
    for (size_t i = 0; i < 64u; ++i) {
        const uint32_t s1 = rotate(e, 6u) ^ rotate(e, 11u) ^ rotate(e, 25u);
        const uint32_t choice = (e & f) ^ (~e & g);
        const uint32_t t1 = h + s1 + choice + k[i] + w[i];
        const uint32_t s0 = rotate(a, 2u) ^ rotate(a, 13u) ^ rotate(a, 22u);
        const uint32_t majority = (a & b) ^ (a & c) ^ (b & c);
        const uint32_t t2 = s0 + majority;
        h = g; g = f; f = e; e = d + t1;
        d = c; c = b; b = a; a = t1 + t2;
    }
    hash->state[0] += a; hash->state[1] += b;
    hash->state[2] += c; hash->state[3] += d;
    hash->state[4] += e; hash->state[5] += f;
    hash->state[6] += g; hash->state[7] += h;
}

void qfli_driver_sha256_init(qfli_driver_sha256 *hash) {
    static const uint32_t initial[8] = {
        0x6a09e667u, 0xbb67ae85u, 0x3c6ef372u, 0xa54ff53au,
        0x510e527fu, 0x9b05688cu, 0x1f83d9abu, 0x5be0cd19u
    };
    memcpy(hash->state, initial, sizeof(initial));
    hash->bytes = 0;
    hash->used = 0;
}

void qfli_driver_sha256_update(qfli_driver_sha256 *hash,
                               const unsigned char *bytes, size_t length) {
    hash->bytes += (uint64_t)length;
    while (length != 0) {
        size_t count = sizeof(hash->block) - hash->used;
        if (count > length) count = length;
        memcpy(hash->block + hash->used, bytes, count);
        hash->used += count;
        bytes += count;
        length -= count;
        if (hash->used == sizeof(hash->block)) {
            compress(hash, hash->block);
            hash->used = 0;
        }
    }
}

void qfli_driver_sha256_final(qfli_driver_sha256 *hash,
                              unsigned char digest[32]) {
    const uint64_t bits = hash->bytes * 8u;
    unsigned char tail[128] = {0x80u};
    const size_t count = hash->used < 56u ? 64u - hash->used : 128u - hash->used;
    for (size_t i = 0; i < 8u; ++i) {
        tail[count - 1u - i] = (unsigned char)(bits >> (i * 8u));
    }
    qfli_driver_sha256_update(hash, tail, count);
    for (size_t i = 0; i < 8u; ++i) {
        digest[i * 4u] = (unsigned char)(hash->state[i] >> 24u);
        digest[i * 4u + 1u] = (unsigned char)(hash->state[i] >> 16u);
        digest[i * 4u + 2u] = (unsigned char)(hash->state[i] >> 8u);
        digest[i * 4u + 3u] = (unsigned char)hash->state[i];
    }
    memset(hash, 0, sizeof(*hash));
}

void qfli_driver_sha256_hex(const unsigned char digest[32], char text[65]) {
    static const char digits[] = "0123456789abcdef";
    for (size_t i = 0; i < 32u; ++i) {
        text[i * 2u] = digits[digest[i] >> 4u];
        text[i * 2u + 1u] = digits[digest[i] & 15u];
    }
    text[64] = '\0';
}
