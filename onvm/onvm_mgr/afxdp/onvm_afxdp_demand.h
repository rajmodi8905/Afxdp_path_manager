/* SPDX-License-Identifier: BSD-3-Clause */
/*********************************************************************
 *                     openNetVM
 *              https://sdnfv.github.io
 *
 *   BSD LICENSE
 *
 * onvm_afxdp_demand.h — per-thread service-demand counters (opt-in).
 *
 * The bottleneck model of the paper needs, for every busy-polling stage, the
 * core time it spends per packet. A busy-polling thread is 100% busy whatever
 * its load, so its CPU time says nothing; instead a profiling build counts the
 * TSC cycles of the loop iterations that did work, and the work itself.
 *
 * Compile-time opt-in: build the manager with -DAFXDP_PROFILE_DEMAND (through
 * EXTRA_CFLAGS). Without it every macro below
 * expands to an empty statement, or to a plain (void) cast of an expression
 * the code evaluated anyway, so the release build is unchanged.
 *
 * Per instrumented loop:
 *   AFXDP_DEMAND_BEGIN(slot, "port0-rx", "rx", -1, core);  before the loop
 *   AFXDP_DEMAND_TICK(slot);           first statement of every iteration
 *   AFXDP_DEMAND_END(slot);            after the loop
 * Anywhere on the thread's packet path:
 *   AFXDP_DEMAND_MOVED(n)   n packets dequeued/received/imported (stage work)
 *   AFXDP_DEMAND_AUX(n)     n frames of side work (TX completions reaped,
 *                           Fill-ring refills) that move no packet onward
 * A tick closes the previous iteration: it is "busy" if MOVED was called in
 * it, "aux" if only AUX was, "idle" otherwise. One RDTSC per iteration.
 ********************************************************************/

#ifndef _ONVM_AFXDP_DEMAND_H_
#define _ONVM_AFXDP_DEMAND_H_

/* The ingress profile (-DAFXDP_PROFILE_INGRESS) samples these per-thread
 * busy/idle counters as a time series, so it turns them on. */
#if defined(AFXDP_PROFILE_INGRESS) && !defined(AFXDP_PROFILE_DEMAND)
#define AFXDP_PROFILE_DEMAND 1
#endif

#ifdef AFXDP_PROFILE_DEMAND

#include <stdbool.h>
#include <stdint.h>

#if !defined(__x86_64__) && !defined(__i386__)
#error "AFXDP_PROFILE_DEMAND reads the x86 time-stamp counter"
#endif

#define AFXDP_DEMAND_MAX_SLOTS 32

enum afxdp_demand_kind {
        AFXDP_DEMAND_POLLING = 0,     /* busy-polling packet-path thread  */
        AFXDP_DEMAND_BACKGROUND = 1,  /* sleeping control thread (CPU time) */
};

/* Work done by the current thread, bumped from anywhere on its path. */
struct afxdp_demand_tls_counters {
        uint64_t moves;
        uint64_t aux;
};
extern __thread struct afxdp_demand_tls_counters afxdp_demand_tls;

/* One slot per instrumented thread. The hot part is written only by its
 * owner; the registry reads it after pthread_join (afxdp_cleanup). */
struct afxdp_demand_slot {
        uint64_t last_tsc;
        uint64_t last_moves;
        uint64_t last_aux;
        uint64_t iterations;
        uint64_t busy_iterations;
        uint64_t busy_cycles;
        uint64_t aux_iterations;
        uint64_t aux_cycles;
        /* Set at registration and at finish only. */
        uint64_t start_tsc;
        uint64_t end_tsc;
        uint64_t base_moves;
        uint64_t base_aux;
        uint64_t packets;
        uint64_t aux_items;
        uint64_t probe_cycles;
        uint64_t thread_cpu_ns;
        uint64_t start_ns;
        uint64_t wall_ns;
        char name[32];
        const char *role;
        int index;
        int cpu_planned;
        int cpu_observed;
        int tid;
        int kind;
        int finished;
} __attribute__((aligned(128)));

static inline uint64_t
afxdp_demand_rdtsc(void) {
        return __builtin_ia32_rdtsc();
}

static inline void
afxdp_demand_tick(struct afxdp_demand_slot *slot) {
        uint64_t now = afxdp_demand_rdtsc();
        uint64_t delta = now - slot->last_tsc;

        slot->last_tsc = now;
        slot->iterations++;
        if (afxdp_demand_tls.moves != slot->last_moves) {
                slot->last_moves = afxdp_demand_tls.moves;
                slot->last_aux = afxdp_demand_tls.aux;
                slot->busy_iterations++;
                slot->busy_cycles += delta;
        } else if (afxdp_demand_tls.aux != slot->last_aux) {
                slot->last_aux = afxdp_demand_tls.aux;
                slot->aux_iterations++;
                slot->aux_cycles += delta;
        }
}

struct afxdp_demand_slot *afxdp_demand_register(const char *name,
                                                const char *role, int index,
                                                int cpu_planned, int kind);
void afxdp_demand_finish(struct afxdp_demand_slot *slot);
void afxdp_demand_emit(bool busy_poll);
/* Read-only view of the registry for the ingress sampler (live, racy reads
 * of single-writer 64-bit counters). Returns the registered slot count. */
unsigned afxdp_demand_slots_view(const struct afxdp_demand_slot **slots);

#define AFXDP_DEMAND_MOVED(n) (afxdp_demand_tls.moves += (uint64_t)(n))
#define AFXDP_DEMAND_AUX(n) (afxdp_demand_tls.aux += (uint64_t)(n))
/* Count the packets an expression returns that is otherwise (void)-cast. */
#define AFXDP_DEMAND_COUNT(expr) AFXDP_DEMAND_MOVED(expr)
#define AFXDP_DEMAND_BEGIN(slot, name, role, index, cpu) \
        struct afxdp_demand_slot *slot = afxdp_demand_register( \
                (name), (role), (index), (cpu), AFXDP_DEMAND_POLLING)
#define AFXDP_DEMAND_BACKGROUND_BEGIN(slot, name, cpu) \
        struct afxdp_demand_slot *slot = afxdp_demand_register( \
                (name), "background", -1, (cpu), AFXDP_DEMAND_BACKGROUND)
#define AFXDP_DEMAND_TICK(slot) afxdp_demand_tick(slot)
#define AFXDP_DEMAND_END(slot) afxdp_demand_finish(slot)
#define AFXDP_DEMAND_EMIT(busy_poll) afxdp_demand_emit(busy_poll)

#else /* !AFXDP_PROFILE_DEMAND: release build, no instrumentation */

#define AFXDP_DEMAND_MOVED(n) do { } while (0)
#define AFXDP_DEMAND_AUX(n) do { } while (0)
#define AFXDP_DEMAND_COUNT(expr) ((void)(expr))
#define AFXDP_DEMAND_BEGIN(slot, name, role, index, cpu) do { } while (0)
#define AFXDP_DEMAND_BACKGROUND_BEGIN(slot, name, cpu) do { } while (0)
#define AFXDP_DEMAND_TICK(slot) do { } while (0)
#define AFXDP_DEMAND_END(slot) do { } while (0)
#define AFXDP_DEMAND_EMIT(busy_poll) do { } while (0)

#endif /* AFXDP_PROFILE_DEMAND */

#endif /* _ONVM_AFXDP_DEMAND_H_ */
