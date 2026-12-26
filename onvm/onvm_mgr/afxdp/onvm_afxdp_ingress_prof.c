/* SPDX-License-Identifier: BSD-3-Clause */
/*********************************************************************
 *                     openNetVM
 *              https://sdnfv.github.io
 *
 *   BSD LICENSE
 *
 * onvm_afxdp_ingress_prof.c — ingress buffer sampler (opt-in build).
 *
 * Built only with -DAFXDP_PROFILE_INGRESS; see onvm_afxdp_ingress_prof.h for
 * what is counted on the datapath. This file adds one sampler thread, pinned
 * to the manager core (a sleeping housekeeping core that the core plan
 * already reserves), that wakes on an absolute CLOCK_MONOTONIC period
 * (default 1 ms) and reads, without writing any datapath cache line:
 *   - per socket: home-pool free frames, the producer/consumer indices of
 *     FILL, RX, TX and completion rings (the shared, kernel-visible ones),
 *     refill debt, outstanding TX, cumulative socket counters, the datapath
 *     counters of the header, and the kernel XDP_STATISTICS (getsockopt);
 *   - cross-chain IPC ring occupancy (combined mode);
 *   - every N ticks, the per-thread AFXDP_PROFILE_DEMAND slots (iterations,
 *     busy iterations and cycles) for busy-fraction time series.
 *
 * Why a sampler rather than per-loop aggregation: ring indices, pool counts
 * and debt are state, readable at any time from another core, so sampling
 * them costs the datapath nothing; only events that cannot be recovered
 * from state (batch sizes, residence, refill outcomes) are counted inline.
 *
 * Output, in AFXDP_PROFILE_INGRESS_DIR (else AFXDP_CHILD_LOG_DIR, else .):
 *   ingress-series.csv   one row per socket per tick (streamed, 1 MiB buffer)
 *   ingress-threads.csv  one row per instrumented thread per N ticks
 *   ingress-profile.json run summary: configuration, clocks, histograms
 * Every row carries CLOCK_MONOTONIC ns and TSC; the summary also records a
 * CLOCK_REALTIME/CLOCK_MONOTONIC pair, so the series can be aligned with the
 * harness's NIC series (CLOCK_MONOTONIC) and generator series (REALTIME).
 *
 * Environment (instrumented build only):
 *   AFXDP_PROFILE_INGRESS_DIR           output directory
 *   AFXDP_PROFILE_INGRESS_PERIOD_US     sampling period, 100..1000000 (1000);
 *                                       0 = no sampler thread (inline counters
 *                                       and the summary only)
 *   AFXDP_PROFILE_INGRESS_CPU           sampler CPU (default: manager core)
 *   AFXDP_PROFILE_INGRESS_THREAD_EVERY  thread rows every N ticks (10)
 ********************************************************************/

#include "onvm_afxdp.h"

#ifdef AFXDP_PROFILE_INGRESS

#include <limits.h>
#include <sys/socket.h>
#include <linux/if_xdp.h>
#include <rte_ring.h>

#ifdef USE_COMBINED
#include "onvm_crosschain_ipc.h"
#endif

#ifndef SOL_XDP
#define SOL_XDP 283
#endif

#define INGRESS_SOCKETS 2

struct ingress_state {
        struct afxdp_manager_ctx *ctx;
        struct afxdp_socket_info *sock[INGRESS_SOCKETS];
        struct afxdp_ingress_sock prof[INGRESS_SOCKETS];
        uint32_t *stamps;
        FILE *series;
        FILE *threads;
        char *series_buffer;
        char dir[PATH_MAX];
        uint64_t period_ns;
        unsigned thread_every;
        pthread_t thread;
        bool attached;
        bool launched;
        /* sampler thread only */
        uint64_t ticks;
        uint64_t overruns;
        uint64_t max_late_ns;
        uint64_t xdp_stat_failures;
        uint64_t start_mono_ns;
        uint64_t start_real_ns;
        uint64_t start_tsc;
        uint64_t end_mono_ns;
        uint64_t end_tsc;
        int sampler_cpu;
        int sampler_core;   /* planned CPU (AFXDP_PROFILE_INGRESS_CPU) */
};

static struct ingress_state ingress;

static uint64_t
ingress_clock_ns(clockid_t clock) {
        struct timespec t;

        clock_gettime(clock, &t);
        return (uint64_t)t.tv_sec * 1000000000ULL + (uint64_t)t.tv_nsec;
}

static uint64_t
ingress_env_u64(const char *name, uint64_t fallback, uint64_t min,
                uint64_t max) {
        const char *text = getenv(name);
        char *end = NULL;
        unsigned long long value;

        if (!text || !*text)
                return fallback;
        errno = 0;
        value = strtoull(text, &end, 10);
        if (errno || !end || *end || value < min || value > max) {
                AFXDP_LOG_WARN("ingress profile: ignoring %s=%s (want %lu..%lu)",
                               name, text, (unsigned long)min,
                               (unsigned long)max);
                return fallback;
        }
        return value;
}

static FILE *
ingress_open(const char *name) {
        char path[PATH_MAX + 64];
        FILE *file;

        snprintf(path, sizeof(path), "%s/%s", ingress.dir, name);
        file = fopen(path, "w");
        if (!file)
                AFXDP_LOG_WARN("ingress profile: cannot write %s: %s", path,
                               strerror(errno));
        return file;
}

static const char *const series_columns =
        "tick,mono_ns,tsc,socket,slice_frames,free_frames,"
        "fill_prod,fill_cons,rx_prod,rx_cons,tx_prod,tx_cons,cq_prod,cq_cons,"
        "refill_debt,outstanding_tx,"
        "rx_packets,fill_submitted,tx_completions,allocator_exhausted,"
        "fill_exhausted,rx_dropped,tx_dropped,"
        "rx_polls,rx_batches,rx_entries,rx_limited,"
        "tx_polls,tx_batches,tx_entries,tx_limited,"
        "fill_polls,fill_batches,fill_entries,fill_limited,"
        "cq_polls,cq_batches,cq_entries,cq_limited,"
        "refill_calls,refill_requested,refill_posted,refill_short_ring,"
        "refill_short_pool,refill_short_other,refill_debt_open,"
        "res_stamped,res_returned,res_overwritten,"
        "xdp_ok,xdp_rx_dropped,xdp_rx_invalid_descs,xdp_tx_invalid_descs,"
        "xdp_rx_ring_full,xdp_rx_fill_ring_empty_descs,"
        "xdp_tx_ring_empty_descs,xing_a2o,xing_o2a\n";

static const char *const thread_columns =
        "tick,mono_ns,tsc,thread,role,kind,cpu_planned,iterations,"
        "busy_iterations,busy_cycles,aux_iterations,aux_cycles,moves,"
        "last_tsc\n";

void
afxdp_ingress_prof_start(struct afxdp_manager_ctx *ctx) {
        const char *dir = getenv("AFXDP_PROFILE_INGRESS_DIR");
        const char *names[INGRESS_SOCKETS] = { "port0", "port1" };

        memset(&ingress, 0, sizeof(ingress));
        ingress.ctx = ctx;
        ingress.sampler_cpu = -1;
        if (!dir || !*dir)
                dir = getenv("AFXDP_CHILD_LOG_DIR");
        if (!dir || !*dir)
                dir = ".";
        snprintf(ingress.dir, sizeof(ingress.dir), "%s", dir);
        /* 0: no sampler thread; the inline counters and the summary stay. */
        ingress.period_ns = 1000ULL * ingress_env_u64(
                "AFXDP_PROFILE_INGRESS_PERIOD_US", 1000, 0, 1000000);
        if (ingress.period_ns && ingress.period_ns < 100000ULL) {
                AFXDP_LOG_WARN("ingress profile: period below 100 us, using "
                               "1000 us");
                ingress.period_ns = 1000000ULL;
        }
        ingress.sampler_core = (int)ingress_env_u64(
                "AFXDP_PROFILE_INGRESS_CPU", (uint64_t)ctx->manager_core, 0,
                CPU_SETSIZE - 1);
        ingress.thread_every = (unsigned)ingress_env_u64(
                "AFXDP_PROFILE_INGRESS_THREAD_EVERY", 10, 1, 1000000);
        /* Overwritten by the sampler; kept for a sampler-less run. */
        ingress.start_real_ns = ingress_clock_ns(CLOCK_REALTIME);
        ingress.start_mono_ns = ingress_clock_ns(CLOCK_MONOTONIC);
        ingress.start_tsc = afxdp_ingress_tsc();
        ingress.stamps = calloc(AFXDP_NUM_FRAMES, sizeof(uint32_t));
        if (!ingress.stamps) {
                AFXDP_LOG_WARN("ingress profile: no memory for residence "
                               "stamps; profile disabled");
                return;
        }
        ingress.sock[0] = ctx->xsk_socket;
        ingress.sock[1] = ctx->xsk_socket_dpdk;
        for (int i = 0; i < INGRESS_SOCKETS; i++) {
                struct afxdp_ingress_sock *p = &ingress.prof[i];

                p->stamp = ingress.stamps;
                p->frame_limit = AFXDP_NUM_FRAMES;
                p->name = names[i];
                /* Publish before any worker thread exists (they are created
                 * after this call, which orders the store before them). */
                if (ingress.sock[i])
                        ingress.sock[i]->iprof = p;
        }
        ingress.attached = true;
        ingress.series = ingress_open("ingress-series.csv");
        ingress.threads = ingress_open("ingress-threads.csv");
        if (ingress.series) {
                ingress.series_buffer = malloc(1 << 20);
                if (ingress.series_buffer)
                        setvbuf(ingress.series, ingress.series_buffer, _IOFBF,
                                1 << 20);
                fputs(series_columns, ingress.series);
        }
        if (ingress.threads)
                fputs(thread_columns, ingress.threads);
        printf("{\"ingress_profile\":true,\"phase\":\"attached\","
               "\"dir\":\"%s\",\"period_ns\":%lu,\"thread_every\":%u,"
               "\"residence_shift\":%u,\"port0\":%s,\"port1\":%s}\n",
               ingress.dir, (unsigned long)ingress.period_ns,
               ingress.thread_every, (unsigned)AFXDP_INGRESS_RESIDENCE_SHIFT,
               ingress.sock[0] ? "true" : "false",
               ingress.sock[1] ? "true" : "false");
        fflush(stdout);
}

static uint32_t
ingress_load_u32(const uint32_t *p) {
        return __atomic_load_n(p, __ATOMIC_ACQUIRE);
}

static void
ingress_sample_socket(int which, uint64_t tick, uint64_t mono, uint64_t tsc,
                      unsigned xing_a2o, unsigned xing_o2a) {
        struct afxdp_socket_info *x = ingress.sock[which];
        const struct afxdp_ingress_sock *p = &ingress.prof[which];
        struct xsk_ring_prod *fq;
        struct xsk_ring_cons *cq;
        struct xdp_statistics st = { 0 };
        socklen_t len = sizeof(st);
        int xdp_ok;
        const struct afxdp_ingress_ring_counters *r = p->ring;

        if (!x || !ingress.series)
                return;
        fq = AFXDP_XSK_FQ(x);
        cq = AFXDP_XSK_CQ(x);
        xdp_ok = getsockopt(xsk_socket__fd(x->xsk), SOL_XDP, XDP_STATISTICS,
                            &st, &len) == 0;
        if (!xdp_ok)
                ingress.xdp_stat_failures++;
        fprintf(ingress.series,
                "%lu,%lu,%lu,%s,%u,%u,"
                "%u,%u,%u,%u,%u,%u,%u,%u,"
                "%u,%u,"
                "%lu,%lu,%lu,%lu,%lu,%lu,%lu,"
                "%lu,%lu,%lu,%lu,%lu,%lu,%lu,%lu,"
                "%lu,%lu,%lu,%lu,%lu,%lu,%lu,%lu,"
                "%lu,%lu,%lu,%lu,%lu,%lu,%d,"
                "%lu,%lu,%lu,"
                "%d,%llu,%llu,%llu,%llu,%llu,%llu,%u,%u\n",
                (unsigned long)tick, (unsigned long)mono, (unsigned long)tsc,
                p->name, x->slice_frame_count, afxdp_frames_available(x),
                ingress_load_u32(fq->producer), ingress_load_u32(fq->consumer),
                ingress_load_u32(x->rx.producer),
                ingress_load_u32(x->rx.consumer),
                ingress_load_u32(x->tx.producer),
                ingress_load_u32(x->tx.consumer),
                ingress_load_u32(cq->producer), ingress_load_u32(cq->consumer),
                __atomic_load_n(&x->fill_refill_debt, __ATOMIC_RELAXED),
                __atomic_load_n(&x->outstanding_tx, __ATOMIC_RELAXED),
                (unsigned long)AFXDP_COUNTER_LOAD(&x->stats, rx_packets),
                (unsigned long)AFXDP_COUNTER_LOAD(&x->stats, fill_submitted),
                (unsigned long)AFXDP_COUNTER_LOAD(&x->stats, tx_completions),
                (unsigned long)AFXDP_COUNTER_LOAD(&x->stats,
                                                  allocator_exhausted),
                (unsigned long)AFXDP_COUNTER_LOAD(&x->stats, fill_exhausted),
                (unsigned long)AFXDP_COUNTER_LOAD(&x->stats, rx_dropped),
                (unsigned long)AFXDP_COUNTER_LOAD(&x->stats, tx_dropped),
                (unsigned long)AFXDP_INGRESS_LOAD(r[0].polls),
                (unsigned long)AFXDP_INGRESS_LOAD(r[0].batches),
                (unsigned long)AFXDP_INGRESS_LOAD(r[0].entries),
                (unsigned long)AFXDP_INGRESS_LOAD(r[0].limited),
                (unsigned long)AFXDP_INGRESS_LOAD(r[1].polls),
                (unsigned long)AFXDP_INGRESS_LOAD(r[1].batches),
                (unsigned long)AFXDP_INGRESS_LOAD(r[1].entries),
                (unsigned long)AFXDP_INGRESS_LOAD(r[1].limited),
                (unsigned long)AFXDP_INGRESS_LOAD(r[2].polls),
                (unsigned long)AFXDP_INGRESS_LOAD(r[2].batches),
                (unsigned long)AFXDP_INGRESS_LOAD(r[2].entries),
                (unsigned long)AFXDP_INGRESS_LOAD(r[2].limited),
                (unsigned long)AFXDP_INGRESS_LOAD(r[3].polls),
                (unsigned long)AFXDP_INGRESS_LOAD(r[3].batches),
                (unsigned long)AFXDP_INGRESS_LOAD(r[3].entries),
                (unsigned long)AFXDP_INGRESS_LOAD(r[3].limited),
                (unsigned long)AFXDP_INGRESS_LOAD(p->refill.calls),
                (unsigned long)AFXDP_INGRESS_LOAD(p->refill.requested),
                (unsigned long)AFXDP_INGRESS_LOAD(p->refill.posted),
                (unsigned long)AFXDP_INGRESS_LOAD(p->refill.short_ring),
                (unsigned long)AFXDP_INGRESS_LOAD(p->refill.short_pool),
                (unsigned long)AFXDP_INGRESS_LOAD(p->refill.short_other),
                AFXDP_INGRESS_LOAD(p->refill.debt_open_tsc) ? 1 : 0,
                (unsigned long)AFXDP_INGRESS_LOAD(p->res.stamped),
                (unsigned long)AFXDP_INGRESS_LOAD(p->res.returned),
                (unsigned long)AFXDP_INGRESS_LOAD(p->res.overwritten),
                xdp_ok,
                (unsigned long long)st.rx_dropped,
                (unsigned long long)st.rx_invalid_descs,
                (unsigned long long)st.tx_invalid_descs,
                (unsigned long long)st.rx_ring_full,
                (unsigned long long)st.rx_fill_ring_empty_descs,
                (unsigned long long)st.tx_ring_empty_descs,
                xing_a2o, xing_o2a);
}

static void
ingress_sample_threads(uint64_t tick, uint64_t mono, uint64_t tsc) {
        const struct afxdp_demand_slot *slots;
        unsigned count;

        if (!ingress.threads)
                return;
        count = afxdp_demand_slots_view(&slots);
        for (unsigned i = 0; i < count; i++) {
                const struct afxdp_demand_slot *s = &slots[i];
                uint64_t moves = __atomic_load_n(&s->last_moves,
                                                 __ATOMIC_RELAXED) -
                                 __atomic_load_n(&s->base_moves,
                                                 __ATOMIC_RELAXED);

                if (!s->name[0])
                        continue;  /* registering right now */
                fprintf(ingress.threads,
                        "%lu,%lu,%lu,%s,%s,%s,%d,%lu,%lu,%lu,%lu,%lu,%lu,"
                        "%lu\n",
                        (unsigned long)tick, (unsigned long)mono,
                        (unsigned long)tsc, s->name,
                        s->role ? s->role : "unknown",
                        s->kind == AFXDP_DEMAND_POLLING ? "polling"
                                                        : "background",
                        s->cpu_planned,
                        (unsigned long)__atomic_load_n(&s->iterations,
                                                       __ATOMIC_RELAXED),
                        (unsigned long)__atomic_load_n(&s->busy_iterations,
                                                       __ATOMIC_RELAXED),
                        (unsigned long)__atomic_load_n(&s->busy_cycles,
                                                       __ATOMIC_RELAXED),
                        (unsigned long)__atomic_load_n(&s->aux_iterations,
                                                       __ATOMIC_RELAXED),
                        (unsigned long)__atomic_load_n(&s->aux_cycles,
                                                       __ATOMIC_RELAXED),
                        (unsigned long)moves,
                        (unsigned long)__atomic_load_n(&s->last_tsc,
                                                       __ATOMIC_RELAXED));
        }
}

static void *
ingress_sampler_main(void *arg) {
        struct afxdp_manager_ctx *ctx = arg;
        struct timespec next;
        uint64_t next_ns;
        uint64_t last_flush;

        afxdp_set_thread_affinity(ingress.sampler_core);
        ingress.sampler_cpu = sched_getcpu();
        ingress.start_real_ns = ingress_clock_ns(CLOCK_REALTIME);
        ingress.start_mono_ns = ingress_clock_ns(CLOCK_MONOTONIC);
        ingress.start_tsc = afxdp_ingress_tsc();
        next_ns = ingress.start_mono_ns;
        last_flush = next_ns;
        while (!ctx->global_exit) {
                uint64_t mono = ingress_clock_ns(CLOCK_MONOTONIC);
                uint64_t tsc = afxdp_ingress_tsc();
                unsigned a2o = 0, o2a = 0;

                if (mono > next_ns && mono - next_ns > ingress.max_late_ns)
                        ingress.max_late_ns = mono - next_ns;
#ifdef USE_COMBINED
                if (ctx->crosschain) {
                        if (ctx->crosschain->afxdp_to_onvm)
                                a2o = rte_ring_count(
                                        ctx->crosschain->afxdp_to_onvm);
                        if (ctx->crosschain->onvm_to_afxdp)
                                o2a = rte_ring_count(
                                        ctx->crosschain->onvm_to_afxdp);
                }
#endif
                for (int i = 0; i < INGRESS_SOCKETS; i++)
                        ingress_sample_socket(i, ingress.ticks, mono, tsc,
                                              a2o, o2a);
                if (ingress.ticks % ingress.thread_every == 0)
                        ingress_sample_threads(ingress.ticks, mono, tsc);
                ingress.ticks++;
                if (mono - last_flush >= 1000000000ULL) {
                        /* Bound what a crash can lose to about a second. */
                        if (ingress.series)
                                fflush(ingress.series);
                        if (ingress.threads)
                                fflush(ingress.threads);
                        last_flush = mono;
                }
                next_ns += ingress.period_ns;
                mono = ingress_clock_ns(CLOCK_MONOTONIC);
                if (mono >= next_ns) {
                        /* Missed at least one period: skip, do not burst. */
                        ingress.overruns += (mono - next_ns) /
                                            ingress.period_ns + 1;
                        next_ns += ((mono - next_ns) / ingress.period_ns + 1) *
                                   ingress.period_ns;
                }
                next.tv_sec = (time_t)(next_ns / 1000000000ULL);
                next.tv_nsec = (long)(next_ns % 1000000000ULL);
                while (clock_nanosleep(CLOCK_MONOTONIC, TIMER_ABSTIME, &next,
                                       NULL) == EINTR)
                        ;
        }
        ingress.end_mono_ns = ingress_clock_ns(CLOCK_MONOTONIC);
        ingress.end_tsc = afxdp_ingress_tsc();
        return NULL;
}

void
afxdp_ingress_prof_launch(struct afxdp_manager_ctx *ctx) {
        int err;

        if (!ingress.attached || ctx->global_exit || !ingress.period_ns ||
            (!ingress.series && !ingress.threads))
                return;
        err = pthread_create(&ingress.thread, NULL, ingress_sampler_main, ctx);
        if (err) {
                AFXDP_LOG_WARN("ingress profile: sampler thread failed: %s",
                               strerror(err));
                return;
        }
        ingress.launched = true;
}

static void
ingress_print_hist(FILE *out, const char *name, const uint64_t *hist,
                   unsigned bins, bool log2) {
        bool first = true;

        fprintf(out, "\"%s\":{\"scale\":\"%s\",\"bins\":[", name,
                log2 ? "log2" : "exact");
        for (unsigned b = 0; b < bins; b++) {
                uint64_t v = __atomic_load_n(&hist[b], __ATOMIC_RELAXED);

                if (!v)
                        continue;
                if (log2)
                        /* bin b holds values in [2^(b-1), 2^b), bin 0: 0 */
                        fprintf(out, "%s[%u,%lu,%lu,%lu]", first ? "" : ",", b,
                                b ? (unsigned long)(1ULL << (b - 1)) : 0UL,
                                b ? (unsigned long)((b < 64 ? (1ULL << b)
                                                            : 0ULL) - 1)
                                  : 0UL,
                                (unsigned long)v);
                else
                        fprintf(out, "%s[%u,%lu]", first ? "" : ",", b,
                                (unsigned long)v);
                first = false;
        }
        fprintf(out, "]}");
}

static void
ingress_write_summary(void) {
        static const char *const ring_names[AFXDP_INGRESS_RINGS] = {
                "rx", "tx", "fill", "cq"
        };
        FILE *out = ingress_open("ingress-profile.json");
        uint64_t mono = ingress.end_mono_ns - ingress.start_mono_ns;
        double tsc_hz = mono && ingress.end_tsc > ingress.start_tsc
                ? (double)(ingress.end_tsc - ingress.start_tsc) * 1e9 /
                  (double)mono
                : 0.0;
        bool first_sock = true;

        if (!out)
                return;
        fprintf(out,
                "{\"schema\":\"afxdp-ingress-profile/1\","
                "\"files\":{\"series\":\"ingress-series.csv\","
                "\"threads\":\"ingress-threads.csv\"},"
                "\"config\":{\"period_ns\":%lu,\"thread_every\":%u,"
                "\"residence_shift\":%u,\"stamp_shift\":%u,"
                "\"num_frames\":%u,\"frame_size\":%u,\"rx_ring\":%u,"
                "\"tx_ring\":%u,\"fill_ring\":%u,\"comp_ring\":%u,"
                "\"rx_batch\":%u,\"tx_batch\":%u,\"refill_batch\":%u,"
                "\"refill_min\":%u,\"manager_core\":%d,"
                "\"sampler_core\":%d,\"sampler_cpu\":%d,\"poll_mode\":%s},"
                "\"clocks\":{\"start_realtime_ns\":%lu,"
                "\"start_monotonic_ns\":%lu,\"start_tsc\":%lu,"
                "\"end_monotonic_ns\":%lu,\"end_tsc\":%lu,"
                "\"tsc_hz_measured\":%.0f,\"tsc_hz_rte\":%lu},"
                "\"sampler\":{\"ticks\":%lu,\"overruns\":%lu,"
                "\"max_late_ns\":%lu,\"xdp_stat_failures\":%lu},"
                "\"sockets\":{",
                (unsigned long)ingress.period_ns, ingress.thread_every,
                (unsigned)AFXDP_INGRESS_RESIDENCE_SHIFT,
                (unsigned)AFXDP_INGRESS_STAMP_SHIFT, AFXDP_NUM_FRAMES,
                AFXDP_FRAME_SIZE, AFXDP_RX_RING_SIZE, AFXDP_TX_RING_SIZE,
                AFXDP_FILL_RING_SIZE, AFXDP_COMP_RING_SIZE,
                AFXDP_RX_BATCH_SIZE, AFXDP_TX_BATCH_SIZE,
                (unsigned)AFXDP_FILL_REFILL_BATCH,
                (unsigned)AFXDP_FILL_REFILL_MIN,
                ingress.ctx->manager_core, ingress.period_ns
                ? ingress.sampler_core : -1, ingress.sampler_cpu,
                ingress.ctx->cfg.xsk_poll_mode ? "true" : "false",
                (unsigned long)ingress.start_real_ns,
                (unsigned long)ingress.start_mono_ns,
                (unsigned long)ingress.start_tsc,
                (unsigned long)ingress.end_mono_ns,
                (unsigned long)ingress.end_tsc, tsc_hz,
                (unsigned long)rte_get_tsc_hz(),
                (unsigned long)ingress.ticks, (unsigned long)ingress.overruns,
                (unsigned long)ingress.max_late_ns,
                (unsigned long)ingress.xdp_stat_failures);
        for (int i = 0; i < INGRESS_SOCKETS; i++) {
                const struct afxdp_ingress_sock *p = &ingress.prof[i];
                const struct afxdp_socket_info *x = ingress.sock[i];

                if (!x)
                        continue;
                fprintf(out, "%s\"%s\":{\"slice_start\":%u,"
                        "\"slice_frames\":%u,\"zero_copy\":%s,\"rings\":{",
                        first_sock ? "" : ",", p->name, x->slice_start,
                        x->slice_frame_count,
                        x->zero_copy_active ? "true" : "false");
                first_sock = false;
                for (int r = 0; r < AFXDP_INGRESS_RINGS; r++) {
                        const struct afxdp_ingress_ring_counters *c =
                                &p->ring[r];

                        fprintf(out, "%s\"%s\":{\"polls\":%lu,\"batches\":%lu,"
                                "\"entries\":%lu,\"limited\":%lu,",
                                r ? "," : "", ring_names[r],
                                (unsigned long)c->polls,
                                (unsigned long)c->batches,
                                (unsigned long)c->entries,
                                (unsigned long)c->limited);
                        ingress_print_hist(out, "batch_hist", c->hist,
                                           AFXDP_INGRESS_BATCH_BINS, false);
                        fputc('}', out);
                }
                fprintf(out, "},\"refill\":{\"calls\":%lu,\"requested\":%lu,"
                        "\"posted\":%lu,\"short_ring\":%lu,"
                        "\"short_pool\":%lu,\"short_other\":%lu,"
                        "\"debt_episodes\":%lu,",
                        (unsigned long)p->refill.calls,
                        (unsigned long)p->refill.requested,
                        (unsigned long)p->refill.posted,
                        (unsigned long)p->refill.short_ring,
                        (unsigned long)p->refill.short_pool,
                        (unsigned long)p->refill.short_other,
                        (unsigned long)p->refill.debt_episodes);
                ingress_print_hist(out, "debt_open_cycles_hist",
                                   p->refill.debt_open_hist,
                                   AFXDP_INGRESS_LOG2_BINS, true);
                fputc(',', out);
                ingress_print_hist(out, "debt_level_hist",
                                   p->refill.debt_level_hist,
                                   AFXDP_INGRESS_LOG2_BINS, true);
                fprintf(out, "},\"residence\":{\"stamped\":%lu,"
                        "\"returned\":%lu,\"overwritten\":%lu,",
                        (unsigned long)p->res.stamped,
                        (unsigned long)__atomic_load_n(&p->res.returned,
                                                       __ATOMIC_RELAXED),
                        (unsigned long)p->res.overwritten);
                ingress_print_hist(out, "cycles_hist", p->res.hist,
                                   AFXDP_INGRESS_LOG2_BINS, true);
                fprintf(out, "}}");
        }
        fprintf(out, "}}\n");
        fclose(out);
}

void
afxdp_ingress_prof_stop(struct afxdp_manager_ctx *ctx) {
        if (!ingress.attached)
                return;
        if (ingress.launched) {
                ctx->global_exit = true;
                pthread_join(ingress.thread, NULL);
                ingress.launched = false;
        } else {
                ingress.end_mono_ns = ingress_clock_ns(CLOCK_MONOTONIC);
                ingress.end_tsc = afxdp_ingress_tsc();
        }
        if (ingress.series)
                fclose(ingress.series);
        if (ingress.threads)
                fclose(ingress.threads);
        ingress.series = ingress.threads = NULL;
        free(ingress.series_buffer);
        ingress.series_buffer = NULL;
        /* Workers are joined: the counters are final. Detach so the
         * shutdown audit's own TX drains are not counted after the
         * summary, then write it. */
        for (int i = 0; i < INGRESS_SOCKETS; i++)
                if (ingress.sock[i])
                        ingress.sock[i]->iprof = NULL;
        ingress_write_summary();
        printf("{\"ingress_profile\":true,\"phase\":\"stopped\","
               "\"ticks\":%lu,\"overruns\":%lu,\"max_late_ns\":%lu}\n",
               (unsigned long)ingress.ticks, (unsigned long)ingress.overruns,
               (unsigned long)ingress.max_late_ns);
        fflush(stdout);
        free(ingress.stamps);
        ingress.stamps = NULL;
        ingress.attached = false;
}

#else /* !AFXDP_PROFILE_INGRESS */

/* Release build: this translation unit is intentionally empty. */
typedef int afxdp_ingress_prof_unused;

#endif /* AFXDP_PROFILE_INGRESS */
