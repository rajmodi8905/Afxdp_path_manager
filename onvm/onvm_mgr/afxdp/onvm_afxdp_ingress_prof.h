/* SPDX-License-Identifier: BSD-3-Clause */
/*********************************************************************
 *                     openNetVM
 *              https://sdnfv.github.io
 *
 *   BSD LICENSE
 *
 * onvm_afxdp_ingress_prof.h — ingress buffer instrumentation (opt-in).
 *
 * Question: when the mlx5 receive queue runs out of buffers (rx_out_of_buffer)
 * what was the state of the buffer supply chain behind it? Candidates are
 * total UMEM exhaustion, delayed frame return, Fill-ring starvation, kernel
 * servicing delay and arrival burstiness. This build records the state that
 * separates them, per AF_XDP socket (= per UMEM slice and home pool):
 *
 *   sampled every period by one sampler thread on the manager core
 *   (no hot-path cost; see onvm_afxdp_ingress_prof.c):
 *     - home-pool free frames (rte_mempool_avail_count / frame ring count)
 *     - FILL, RX, TX and completion ring producer/consumer indices
 *     - refill debt, outstanding TX, kernel XDP_STATISTICS
 *     - every cumulative counter below, and per-thread busy/idle iterations
 *       (the AFXDP_PROFILE_DEMAND slots, which this build turns on)
 *   counted on the datapath (this header; one branch per hook when the
 *   socket is not instrumented, a few plain stores per *batch* otherwise):
 *     - RX, TX, FILL and CQ batch-size histograms (exact sizes 0..256)
 *     - refill attempts, requested/posted frames, shortfall reasons, and the
 *       time a refill debt stays open (log2 TSC-cycle histogram)
 *     - frame residence: RX descriptor consumption -> frame back in its home
 *       pool through the manager's free path, for 1 in 2^SHIFT frames chosen
 *       by frame number, as a log2 TSC-cycle histogram
 *
 * Compile-time opt-in: build the manager with -DAFXDP_PROFILE_INGRESS
 * (through EXTRA_CFLAGS, repeating -fno-strict-aliasing). Without it every
 * macro below is an empty statement whose arguments are never evaluated, the
 * socket structure has no extra field, and the release build is unchanged.
 *
 * Writers. Every ring hook runs on the one thread that owns that ring of
 * that socket (RX/FILL: the port's RX thread; TX/CQ: the port's TX thread,
 * or the RX thread of a one-NF native chain). Those counters use relaxed
 * load+store (no lock prefix); the sampler reads them with relaxed loads.
 * Residence returns can happen on any thread, so those counters use relaxed
 * atomic adds; they are touched for sampled frames only.
 ********************************************************************/

#ifndef _ONVM_AFXDP_INGRESS_PROF_H_
#define _ONVM_AFXDP_INGRESS_PROF_H_

#ifdef AFXDP_PROFILE_INGRESS

#include <stdbool.h>
#include <stdint.h>

#if !defined(__x86_64__) && !defined(__i386__)
#error "AFXDP_PROFILE_INGRESS reads the x86 time-stamp counter"
#endif

/* 1 in 2^SHIFT frames (by global frame number) carries a residence stamp. */
#ifndef AFXDP_INGRESS_RESIDENCE_SHIFT
#define AFXDP_INGRESS_RESIDENCE_SHIFT 4
#endif
/* Stamps hold TSC >> 4 in 32 bits: wraps after 2^36 cycles (~23 s at 3 GHz),
 * far above any residence; durations use modular differences. */
#define AFXDP_INGRESS_STAMP_SHIFT 4

#define AFXDP_INGRESS_BATCH_MAX 256
#define AFXDP_INGRESS_BATCH_BINS (AFXDP_INGRESS_BATCH_MAX + 2) /* 0..256, >256 */
#define AFXDP_INGRESS_LOG2_BINS 64

enum afxdp_ingress_ring {
        AFXDP_INGRESS_RX = 0,
        AFXDP_INGRESS_TX = 1,
        AFXDP_INGRESS_FILL = 2,
        AFXDP_INGRESS_CQ = 3,
        AFXDP_INGRESS_RINGS = 4,
};

/* One ring of one socket. "limited": RX/CQ returned the whole budget (more
 * entries were probably waiting); TX/FILL posted fewer than wanted. */
struct afxdp_ingress_ring_counters {
        uint64_t polls;
        uint64_t batches;
        uint64_t entries;
        uint64_t limited;
        uint64_t hist[AFXDP_INGRESS_BATCH_BINS];
} __attribute__((aligned(64)));

struct afxdp_ingress_refill_counters {
        uint64_t calls;          /* refill attempts with a debt to repay   */
        uint64_t requested;      /* min(debt, batch) summed over attempts  */
        uint64_t posted;         /* frames put on the Fill ring            */
        uint64_t short_ring;     /* attempts limited by Fill-ring room     */
        uint64_t short_pool;     /* attempts limited by free home frames   */
        uint64_t short_other;    /* reserve failure / invalid frames       */
        uint64_t debt_open_tsc;  /* TSC when debt went 0 -> >0, 0: closed  */
        uint64_t debt_episodes;  /* closed episodes                        */
        uint64_t debt_open_hist[AFXDP_INGRESS_LOG2_BINS]; /* log2 cycles   */
        uint64_t debt_level_hist[AFXDP_INGRESS_LOG2_BINS]; /* log2 debt
                                                  right after each RX burst */
} __attribute__((aligned(64)));

struct afxdp_ingress_residence {
        /* RX thread only */
        uint64_t stamped;
        uint64_t overwritten;    /* stamped again before a return was seen:
                                  * the frame went home by a path the manager
                                  * does not see (an ONVM NF's mbuf free)  */
        /* any thread, atomic */
        uint64_t returned __attribute__((aligned(64)));
        uint64_t hist[AFXDP_INGRESS_LOG2_BINS];   /* log2 cycles RX -> home */
} __attribute__((aligned(64)));

struct afxdp_ingress_sock {
        struct afxdp_ingress_ring_counters ring[AFXDP_INGRESS_RINGS];
        struct afxdp_ingress_refill_counters refill;
        struct afxdp_ingress_residence res;
        uint32_t *stamp;          /* global frame number -> stamp (shared) */
        uint32_t frame_limit;     /* AFXDP_NUM_FRAMES                      */
        const char *name;
};

/* --- pure helpers (unit-tested in tests/ingress_prof) ------------------ */

static inline unsigned
afxdp_ingress_log2_bin(uint64_t value) {
        /* 0 -> 0, 1 -> 1, 2..3 -> 2, 4..7 -> 3, ..., capped at 63 */
        unsigned bin = value ? 64u - (unsigned)__builtin_clzll(value) : 0u;
        return bin < AFXDP_INGRESS_LOG2_BINS ? bin : AFXDP_INGRESS_LOG2_BINS - 1;
}

static inline unsigned
afxdp_ingress_batch_bin(uint64_t size) {
        return size <= AFXDP_INGRESS_BATCH_MAX ? (unsigned)size
                                               : AFXDP_INGRESS_BATCH_MAX + 1;
}

static inline uint32_t
afxdp_ingress_stamp_of(uint64_t tsc) {
        return (uint32_t)(tsc >> AFXDP_INGRESS_STAMP_SHIFT) | 1u; /* never 0 */
}

/* Cycles from a stamp to now (modular; exact to 2^STAMP_SHIFT cycles). */
static inline uint64_t
afxdp_ingress_stamp_age(uint32_t stamp, uint64_t now_tsc) {
        uint32_t now = afxdp_ingress_stamp_of(now_tsc);
        return (uint64_t)(uint32_t)(now - stamp) << AFXDP_INGRESS_STAMP_SHIFT;
}

static inline bool
afxdp_ingress_frame_sampled(uint32_t frame_number) {
        return (frame_number &
                ((1u << AFXDP_INGRESS_RESIDENCE_SHIFT) - 1u)) == 0;
}

/* --- single-writer counter helpers -------------------------------------- */

#define AFXDP_INGRESS_LOAD(field) __atomic_load_n(&(field), __ATOMIC_RELAXED)
#define AFXDP_INGRESS_BUMP(field, value)                                     \
        __atomic_store_n(&(field),                                           \
                         __atomic_load_n(&(field), __ATOMIC_RELAXED) +       \
                                 (uint64_t)(value),                          \
                         __ATOMIC_RELAXED)
#define AFXDP_INGRESS_ATOMIC_ADD(field, value)                               \
        __atomic_fetch_add(&(field), (uint64_t)(value), __ATOMIC_RELAXED)

static inline uint64_t
afxdp_ingress_tsc(void) {
        return __builtin_ia32_rdtsc();
}

static inline void
afxdp_ingress_batch(struct afxdp_ingress_sock *p, unsigned ring,
                    uint64_t got, uint64_t want, bool limited_if_short) {
        struct afxdp_ingress_ring_counters *r = &p->ring[ring];

        AFXDP_INGRESS_BUMP(r->polls, 1);
        if (limited_if_short ? got < want : (got > 0 && got >= want))
                AFXDP_INGRESS_BUMP(r->limited, 1);
        if (got == 0)
                return;
        AFXDP_INGRESS_BUMP(r->batches, 1);
        AFXDP_INGRESS_BUMP(r->entries, got);
        AFXDP_INGRESS_BUMP(r->hist[afxdp_ingress_batch_bin(got)], 1);
}

/* Global frame number of a descriptor address (aligned or unaligned UMEM). */
static inline uint64_t
afxdp_ingress_frame_number(uint64_t addr) {
        return xsk_umem__add_offset_to_addr(addr) / AFXDP_FRAME_SIZE;
}

/* RX thread: record the burst and stamp the sampled frames. */
static inline void
afxdp_ingress_rx(struct afxdp_socket_info *xsk, uint32_t idx_rx,
                 uint32_t rcvd, uint32_t budget) {
        struct afxdp_ingress_sock *p = xsk->iprof;
        uint32_t stamp;

        if (!p)
                return;
        afxdp_ingress_batch(p, AFXDP_INGRESS_RX, rcvd, budget, false);
        if (rcvd == 0)
                return;
        stamp = afxdp_ingress_stamp_of(afxdp_ingress_tsc());
        for (uint32_t i = 0; i < rcvd; i++) {
                uint64_t frame = afxdp_ingress_frame_number(
                        xsk_ring_cons__rx_desc(&xsk->rx, idx_rx + i)->addr);

                if (frame >= p->frame_limit ||
                    !afxdp_ingress_frame_sampled((uint32_t)frame))
                        continue;
                if (__atomic_load_n(&p->stamp[frame], __ATOMIC_RELAXED))
                        AFXDP_INGRESS_BUMP(p->res.overwritten, 1);
                __atomic_store_n(&p->stamp[frame], stamp, __ATOMIC_RELAXED);
                AFXDP_INGRESS_BUMP(p->res.stamped, 1);
        }
}

/* Any thread, inside the home socket's free path: close a residence stamp.
 * *now caches one TSC read per free call (0 = not read yet). */
static inline void
afxdp_ingress_return(struct afxdp_socket_info *xsk, uint64_t frame,
                     uint64_t *now) {
        struct afxdp_ingress_sock *p = xsk->iprof;
        uint32_t stamp;

        if (!p || frame >= p->frame_limit ||
            !afxdp_ingress_frame_sampled((uint32_t)frame) ||
            !__atomic_load_n(&p->stamp[frame], __ATOMIC_RELAXED))
                return;
        stamp = __atomic_exchange_n(&p->stamp[frame], 0, __ATOMIC_RELAXED);
        if (!stamp)
                return;
        if (!*now)
                *now = afxdp_ingress_tsc();
        AFXDP_INGRESS_ATOMIC_ADD(p->res.returned, 1);
        AFXDP_INGRESS_ATOMIC_ADD(
                p->res.hist[afxdp_ingress_log2_bin(
                        afxdp_ingress_stamp_age(stamp, *now))], 1);
}

/* RX thread, just before fill_refill_debt += rcvd. */
static inline void
afxdp_ingress_debt_add(struct afxdp_socket_info *xsk, uint32_t rcvd) {
        struct afxdp_ingress_sock *p = xsk->iprof;
        uint32_t debt;

        if (!p || rcvd == 0)
                return;
        debt = xsk->fill_refill_debt;
        if (debt == 0 && !p->refill.debt_open_tsc)
                AFXDP_INGRESS_BUMP(p->refill.debt_open_tsc,
                                   afxdp_ingress_tsc());
        AFXDP_INGRESS_BUMP(
                p->refill.debt_level_hist[afxdp_ingress_log2_bin(
                        (uint64_t)debt + rcvd)], 1);
}

/* RX thread, at every exit of a refill attempt that had a debt to repay,
 * after fill_refill_debt was reduced by what was posted. pool_free: the
 * free-frame count the caller saw, or UINT32_MAX if it did not read one. */
static inline void
afxdp_ingress_refill(struct afxdp_socket_info *xsk, struct xsk_ring_prod *fq,
                     uint32_t requested, uint32_t posted, uint32_t pool_free) {
        struct afxdp_ingress_sock *p = xsk->iprof;
        uint64_t open;

        if (!p)
                return;
        AFXDP_INGRESS_BUMP(p->refill.calls, 1);
        AFXDP_INGRESS_BUMP(p->refill.requested, requested);
        AFXDP_INGRESS_BUMP(p->refill.posted, posted);
        afxdp_ingress_batch(p, AFXDP_INGRESS_FILL, posted, requested, true);
        if (posted < requested) {
                /* Ring room first (re-read: the caller's value may have been
                 * clamped further), then the pool. A caller that did not
                 * read the pool (UINT32_MAX) got fewer frames from the
                 * allocator than asked: the pool ran short. */
                if (xsk_prod_nb_free(fq, requested) < requested)
                        AFXDP_INGRESS_BUMP(p->refill.short_ring, 1);
                else if (pool_free == UINT32_MAX || pool_free < requested)
                        AFXDP_INGRESS_BUMP(p->refill.short_pool, 1);
                else
                        AFXDP_INGRESS_BUMP(p->refill.short_other, 1);
        }
        open = p->refill.debt_open_tsc;
        if (open && xsk->fill_refill_debt == 0) {
                AFXDP_INGRESS_BUMP(
                        p->refill.debt_open_hist[afxdp_ingress_log2_bin(
                                afxdp_ingress_tsc() - open)], 1);
                AFXDP_INGRESS_BUMP(p->refill.debt_episodes, 1);
                __atomic_store_n(&p->refill.debt_open_tsc, 0,
                                 __ATOMIC_RELAXED);
        }
}

static inline void
afxdp_ingress_ring_batch(struct afxdp_socket_info *xsk, unsigned ring,
                         uint32_t got, uint32_t want) {
        if (xsk->iprof)
                afxdp_ingress_batch(xsk->iprof, ring, got, want,
                                    ring == AFXDP_INGRESS_TX);
}

struct afxdp_manager_ctx;
void afxdp_ingress_prof_start(struct afxdp_manager_ctx *ctx);
void afxdp_ingress_prof_launch(struct afxdp_manager_ctx *ctx);
void afxdp_ingress_prof_stop(struct afxdp_manager_ctx *ctx);

#define AFXDP_INGRESS_RX_BURST(xsk, idx, rcvd, budget) \
        afxdp_ingress_rx((xsk), (idx), (rcvd), (budget))
#define AFXDP_INGRESS_RETURN(xsk, frame, now) \
        afxdp_ingress_return((xsk), (frame), (now))
#define AFXDP_INGRESS_NOW_DECL(now) uint64_t now = 0
#define AFXDP_INGRESS_DEBT_ADD(xsk, rcvd) afxdp_ingress_debt_add((xsk), (rcvd))
#define AFXDP_INGRESS_REFILL(xsk, fq, requested, posted, pool_free) \
        afxdp_ingress_refill((xsk), (fq), (requested), (posted), (pool_free))
#define AFXDP_INGRESS_TX_BATCH(xsk, got, want) \
        afxdp_ingress_ring_batch((xsk), AFXDP_INGRESS_TX, (got), (want))
#define AFXDP_INGRESS_CQ_BATCH(xsk, got, want) \
        afxdp_ingress_ring_batch((xsk), AFXDP_INGRESS_CQ, (got), (want))
#define AFXDP_INGRESS_START(ctx) afxdp_ingress_prof_start(ctx)
#define AFXDP_INGRESS_LAUNCH(ctx) afxdp_ingress_prof_launch(ctx)
#define AFXDP_INGRESS_STOP(ctx) afxdp_ingress_prof_stop(ctx)

#else /* !AFXDP_PROFILE_INGRESS: release build, no instrumentation */

#define AFXDP_INGRESS_RX_BURST(xsk, idx, rcvd, budget) do { } while (0)
#define AFXDP_INGRESS_RETURN(xsk, frame, now) do { } while (0)
#define AFXDP_INGRESS_NOW_DECL(now) do { } while (0)
#define AFXDP_INGRESS_DEBT_ADD(xsk, rcvd) do { } while (0)
#define AFXDP_INGRESS_REFILL(xsk, fq, requested, posted, pool_free) \
        do { } while (0)
#define AFXDP_INGRESS_TX_BATCH(xsk, got, want) do { } while (0)
#define AFXDP_INGRESS_CQ_BATCH(xsk, got, want) do { } while (0)
#define AFXDP_INGRESS_START(ctx) do { } while (0)
#define AFXDP_INGRESS_LAUNCH(ctx) do { } while (0)
#define AFXDP_INGRESS_STOP(ctx) do { } while (0)

#endif /* AFXDP_PROFILE_INGRESS */

#endif /* _ONVM_AFXDP_INGRESS_PROF_H_ */
