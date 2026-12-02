/*
 * Shared definitions for the zero-copy proof experiments (tests/zc_proof).
 *
 * Model under test (ipc_zero_copy_final_plan.md, sections 3.1-3.8):
 *   - UMEM = one DPDK memzone (same VA in every DPDK process)
 *   - every 4 KiB UMEM frame has exactly one permanent pinned-extbuf mbuf
 *   - Slice A = frames [0, HALF), Pool A; Slice B = [HALF, NFR), Pool B
 *   - crossing a chain boundary passes the mbuf pointer; payload never moves
 *
 * Nothing here is manager code. These are standalone experiment programs.
 */
#ifndef ZC_COMMON_H
#define ZC_COMMON_H

#include <stdint.h>
#include <stdio.h>
#include <rte_atomic.h>
#include <rte_mbuf.h>
#include <rte_mempool.h>
#include <rte_memzone.h>
#include <rte_ring.h>

#ifndef ZC_NFR
#define ZC_NFR 65536u /* same as AFXDP_NUM_FRAMES */
#endif
#define ZC_HALF (ZC_NFR / 2)
#define ZC_FSZ 4096u  /* same as AFXDP_FRAME_SIZE */
#define ZC_HEADROOM 256u /* XDP_PACKET_HEADROOM: RX desc addr = frame + 256 */

#define ZC_MZ_UMEM "zc_umem"
#define ZC_MZ_SHARED "zc_shared"
#define ZC_POOL_A "zc_pool_A"
#define ZC_POOL_B "zc_pool_B"
#define ZC_RING_TO_NF "zc_to_nf"
#define ZC_RING_OUT_TX1 "zc_out_tx1" /* NF -> manager -> Port 1 TX */
#define ZC_RING_OUT_O2A "zc_out_o2a" /* NF -> manager -> native -> Port 0 TX */
#define ZC_RING_SIZE 8192u

/* Packet stamp written in place by the receiving worker (UDP payload start). */
#define ZC_STAMP_OFF 42u
#define ZC_MARK_OFF 54u
#define ZC_MAGIC 0x5A43u
struct zc_stamp {
        uint32_t magic;
        uint32_t frame;
        uint32_t seq;
} __attribute__((packed));
static inline uint32_t zc_nf_mark(uint32_t frame) { return ~frame ^ 0x00C0FFEEu; }

/* Routes, carried in mbuf->udata64 (metadata only). */
enum { ZC_R_TX1 = 1, ZC_R_O2A = 2, ZC_R_LOOP = 3 /* E1: back to producer */ };

/* Frame ownership states: one byte per frame, one global table. */
enum {
        S_FREE = 0,   /* in its home mempool (ring or some lcore cache) */
        S_FQ0, S_FQ1, /* posted on the fill ring of port 0 / port 1 */
        S_NATIVE,     /* held by the native chain as a holder (addr, len) */
        S_NF,         /* DPDK-owned: in the NF ring, in the NF, or in the NF out ring */
        S_TX0, S_TX1, /* submitted on the TX ring of port 0 / port 1, awaiting CQ */
        S_MAX
};
static const char *const zc_state_name[S_MAX] = { "FREE", "FQ0", "FQ1", "NATIVE", "NF", "TX0", "TX1" };

struct zc_proc_stats {
        uint64_t seen, mutated, dropped, returned, ring_full;
        uint64_t bad_flags, bad_pool, bad_addr, bad_table, bad_stamp, bad_state, bad_shape;
};

struct zc_shared {
        uintptr_t umem_va;
        uint64_t umem_len;
        struct rte_mbuf *frame_mbuf[ZC_NFR]; /* frame index -> its permanent mbuf (read-only after init) */
        volatile uint8_t state[ZC_NFR];
        volatile int stop;          /* NF exits when set */
        volatile int nf_ready;
        uint32_t drop_ppm;          /* NF drops this fraction (exercises NF-side free) */
        uint32_t nf_mode;           /* 0 normal, see zc_mech.c for guard-experiment modes */
        uint32_t nf_work_cycles;    /* busy work per packet in the NF (makes it hold frames most of the time) */
        rte_atomic64_t violations;  /* any illegal ownership transition, anywhere */
        char first_violation[256];
        struct zc_proc_stats nf;
};

/* Atomic ownership transition: exactly one owner may move a frame. */
static __thread const char *zc_who = "?";
static inline int zc_trans(struct zc_shared *s, uint32_t f, uint8_t from, uint8_t to) {
        uint8_t want = from;
        if (f >= ZC_NFR || !__atomic_compare_exchange_n(&s->state[f], &from, to, 0,
                                                         __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE)) {
                if (rte_atomic64_add_return(&s->violations, 1) == 1)
                        snprintf(s->first_violation, sizeof(s->first_violation),
                                 "[%s] frame %u: wanted %s -> %s but it was %s", zc_who, f,
                                 zc_state_name[want < S_MAX ? want : 0], zc_state_name[to < S_MAX ? to : 0],
                                 from < S_MAX ? zc_state_name[from] : "?");
                return 0;
        }
        return 1;
}

static inline uint32_t zc_frame_of_mbuf(const struct zc_shared *s, const struct rte_mbuf *m) {
        return (uint32_t)(((uintptr_t)m->buf_addr - s->umem_va) / ZC_FSZ);
}

/*
 * Boundary guard from plan section 3.8. Returns 0 if the mbuf may cross
 * zero-copy, otherwise a reason code (never copied, never transmitted).
 */
enum { G_OK = 0, G_SEGS, G_NEXT, G_REFCNT, G_NOT_PINNED, G_POOL, G_ADDR, G_BOUNDS, G_LEN, G_TABLE };
static const char *const zc_guard_name[] = { "ok", "nb_segs", "next", "refcnt", "not-pinned-extbuf",
                                             "foreign-pool", "buf_addr-outside-umem", "data-outside-frame",
                                             "data_len!=pkt_len", "frame-table-mismatch" };
static inline int zc_guard(const struct zc_shared *s, const struct rte_mbuf *m,
                           const struct rte_mempool *pa, const struct rte_mempool *pb) {
        uintptr_t b = (uintptr_t)m->buf_addr;
        if (m->nb_segs != 1) return G_SEGS;
        if (m->next != NULL) return G_NEXT;
        if (rte_mbuf_refcnt_read(m) != 1) return G_REFCNT;
        if (!RTE_MBUF_HAS_EXTBUF(m) || !RTE_MBUF_HAS_PINNED_EXTBUF(m) ||
            rte_mbuf_ext_refcnt_read(m->shinfo) != 1) return G_NOT_PINNED;
        if (m->pool != pa && m->pool != pb) return G_POOL;
        if (b < s->umem_va || b >= s->umem_va + s->umem_len || (b - s->umem_va) % ZC_FSZ) return G_ADDR;
        if ((uint32_t)m->data_off + m->data_len > m->buf_len || m->buf_len > ZC_FSZ) return G_BOUNDS;
        if (m->data_len != m->pkt_len) return G_LEN;
        if (s->frame_mbuf[zc_frame_of_mbuf(s, m)] != m) return G_TABLE;
        return G_OK;
}

#endif
