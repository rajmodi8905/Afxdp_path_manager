/* SPDX-License-Identifier: BSD-3-Clause */
/* Is plain memcpy a fair copying baseline? Time to copy one frame between two
 * buffer slots that are not in the cache, with memcpy and four alternatives, on one
 * core and without a NIC. 32,768 frames in random order per round, 31 rounds with
 * the methods in turn. Prints the median and the 10th and 90th percentile.
 * gcc -O3 -march=native -o copy_methods copy_methods.c && taskset -c 26 ./copy_methods
 * Result on amma: reproduce/inputs/december30-copy-methods.txt */
#define _GNU_SOURCE
#include <immintrin.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <time.h>
#define FRAMES 32768u
#define SLOT 4096u
#define HEADROOM 256u
static double now(void) { struct timespec t; clock_gettime(CLOCK_MONOTONIC, &t); return t.tv_sec * 1e9 + t.tv_nsec; }
static inline void ahead(const uint8_t *p, uint32_t len) { for (uint32_t o = 0; o < len; o += 64) _mm_prefetch((const char *)p + o, _MM_HINT_T0); }
static inline void stream(uint8_t *d, const uint8_t *s, uint32_t len) {
        uint32_t o = len < 64 ? len : 64;
        memcpy(d, s, o);
        if (((uintptr_t)d & 31) == 0)
                for (; o + 32 <= len; o += 32)
                        _mm256_stream_si256((__m256i *)(d + o), _mm256_loadu_si256((const __m256i *)(s + o)));
        memcpy(d + o, s + o, len - o);
}
int main(void) {
        size_t bytes = (size_t)FRAMES * SLOT;
        uint8_t *a = mmap(NULL, 2 * bytes, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
        madvise(a, 2 * bytes, MADV_HUGEPAGE);
        memset(a, 1, 2 * bytes);
        uint8_t *b = a + bytes;
        uint32_t *so = malloc(FRAMES * 4), *to = malloc(FRAMES * 4);
        for (uint32_t i = 0; i < FRAMES; i++) so[i] = to[i] = i;
        srand(1);
        for (uint32_t i = FRAMES - 1; i; i--) { uint32_t j = rand() % (i + 1), t = so[i]; so[i] = so[j]; so[j] = t; j = rand() % (i + 1); t = to[i]; to[i] = to[j]; to[j] = t; }
        uint32_t sizes[] = {60, 508, 1020, 1514};
        const char *names[] = {"memcpy", "avx2 loop", "avx2 loop, 2 source lines 1 ahead", "memcpy, whole source 1 ahead", "non-temporal"};
        static double times[5][31];
        for (unsigned z = 0; z < 4; z++) {
                uint32_t len = sizes[z];
                for (int rep = -2; rep < 31; rep++)            /* two unrecorded rounds, then rounds of all methods in turn */
                        for (int k = 0; k < 5; k++) {
                                int m = (k + rep + 5) % 5;
                                double x = now();
                                for (uint32_t f = 0; f < FRAMES; f++) {
                                        const uint8_t *s = a + (size_t)so[f] * SLOT + HEADROOM;
                                        uint8_t *d = b + (size_t)to[f] * SLOT + HEADROOM;
                                        if (m >= 2 && f + 1 < FRAMES) ahead(a + (size_t)so[f + 1] * SLOT + HEADROOM, m == 2 ? 128 : len);
                                        if (m == 0 || m == 3) memcpy(d, s, len);
                                        else if (m == 4) stream(d, s, len);
                                        else {
                                                uint32_t o = 0;
                                                for (; o + 32 <= len; o += 32) _mm256_storeu_si256((__m256i *)(d + o), _mm256_loadu_si256((const __m256i *)(s + o)));
                                                if (o < len) _mm256_storeu_si256((__m256i *)(d + len - 32), _mm256_loadu_si256((const __m256i *)(s + len - 32)));
                                        }
                                }
                                if (rep >= 0) times[m][rep] = (now() - x) / FRAMES;
                        }
                for (int m = 0; m < 5; m++) {
                        double *v = times[m];
                        for (int i = 1; i < 31; i++) for (int j = i; j && v[j] < v[j - 1]; j--) { double x = v[j]; v[j] = v[j - 1]; v[j - 1] = x; }
                        printf("%4u B %-34s median %3.0f ns (%3.0f-%3.0f)\n", len + 4, names[m], v[15], v[3], v[27]);
                }
        }
        return 0;
}
