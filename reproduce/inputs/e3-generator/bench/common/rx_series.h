// SPDX-License-Identifier: BSD-3-Clause
/*
 * Opt-in receive-counter time series for the sequenced generators (used to
 * time an NF failure's traffic gap). Disabled unless the generator is given
 * --rx-series PATH: then a plain pthread (not an EAL lcore; it inherits the
 * main thread's CPU) wakes on a fixed CLOCK_MONOTONIC schedule, reads the
 * offered/received counters the workers already keep, and appends one CSV
 * row stamped with CLOCK_REALTIME nanoseconds. The TX/RX workers are not
 * changed either way. Rows are flushed as written so a failed run keeps them.
 *
 * Columns: realtime_ns, monotonic_ns, warmup_offered, warmup_received,
 * measured_offered, measured_received (cumulative packet counts).
 */
#ifndef BENCH_RX_SERIES_H
#define BENCH_RX_SERIES_H

#include <errno.h>
#include <inttypes.h>
#include <pthread.h>
#include <stdatomic.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <time.h>

#define RX_SERIES_DEFAULT_INTERVAL_MS 100u

/* Index 0 = warmup phase, 1 = measured phase. */
struct rx_series_counts {
    uint64_t offered[2], received[2];
};

struct rx_series {
    const char *path;                       /* NULL: disabled */
    unsigned interval_ms;
    void (*read)(struct rx_series_counts *counts);
    FILE *file;
    pthread_t thread;
    atomic_bool stop;
    bool started;
};

static inline uint64_t rx_series_clock_ns(clockid_t clock) {
    struct timespec now;
    clock_gettime(clock, &now);
    return (uint64_t)now.tv_sec * 1000000000ULL + (uint64_t)now.tv_nsec;
}

static inline void rx_series_row(struct rx_series *series) {
    struct rx_series_counts counts;
    memset(&counts, 0, sizeof(counts));
    uint64_t monotonic = rx_series_clock_ns(CLOCK_MONOTONIC);
    uint64_t realtime = rx_series_clock_ns(CLOCK_REALTIME);
    series->read(&counts);
    fprintf(series->file, "%" PRIu64 ",%" PRIu64 ",%" PRIu64 ",%" PRIu64 ",%" PRIu64 ",%" PRIu64 "\n",
            realtime, monotonic, counts.offered[0], counts.received[0],
            counts.offered[1], counts.received[1]);
    fflush(series->file);
}

static inline void *rx_series_main(void *argument) {
    struct rx_series *series = argument;
    struct timespec next;
    clock_gettime(CLOCK_MONOTONIC, &next);
    while (!atomic_load(&series->stop)) {
        rx_series_row(series);
        next.tv_nsec += (long)series->interval_ms * 1000000L;
        while (next.tv_nsec >= 1000000000L) {next.tv_nsec -= 1000000000L; next.tv_sec++;}
        while (!atomic_load(&series->stop) &&
               clock_nanosleep(CLOCK_MONOTONIC, TIMER_ABSTIME, &next, NULL) == EINTR) {}
    }
    rx_series_row(series);                  /* closing row */
    return NULL;
}

/* 0 when disabled or started, -1 on failure. */
static inline int rx_series_start(struct rx_series *series) {
    if (!series->path)
        return 0;
    if (!series->interval_ms)
        series->interval_ms = RX_SERIES_DEFAULT_INTERVAL_MS;
    series->file = fopen(series->path, "w");
    if (!series->file)
        return -1;
    fprintf(series->file, "realtime_ns,monotonic_ns,warmup_offered,warmup_received,"
            "measured_offered,measured_received\n");
    atomic_store(&series->stop, false);
    if (pthread_create(&series->thread, NULL, rx_series_main, series)) {
        fclose(series->file);
        series->file = NULL;
        return -1;
    }
    series->started = true;
    return 0;
}

/* Joins the sampler (one final row is written). 0 on success or if disabled. */
static inline int rx_series_stop(struct rx_series *series) {
    if (!series->started)
        return 0;
    atomic_store(&series->stop, true);
    pthread_join(series->thread, NULL);
    series->started = false;
    int status = fclose(series->file);
    series->file = NULL;
    return status ? -1 : 0;
}

#endif
