/* SPDX-License-Identifier: BSD-3-Clause */
/*
 * Deterministic and randomized fail-stop tests of XPM's deferred drop
 * (onvm_pkt_common.c compiled unchanged, with test hooks at XPM_TEST_POINT
 * and a counting rte_pktmbuf_free).
 *
 * Model. Frames live in shared memory. An NF child process holds frames
 * tagged with its instance id (as after its dequeue) and drops them through
 * the production helper; the parent plays the manager: it consumes the NF's
 * tx_q (owner = 0, free, as onvm_combined_control.c does for action DROP)
 * and, after the child dies, runs the recovery that stop_nf() runs: drain the
 * dead NF's rings, then free every frame still tagged with the dead NF that
 * is on no ring (sweep_owned_frames). The invariant checked: every frame the
 * NF held is returned to its home pool exactly once, and no other frame is
 * touched. The real DPDK allocator, DMA and the manager's park/epoch logic
 * are outside this test.
 */
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

#include <rte_eal.h>
#include <rte_mbuf.h>
#include <rte_ring.h>

#include "onvm_common.h"

/* Always evaluated (the DPDK build defines NDEBUG, which removes assert). */
#define CHECK(x) do { if (!(x)) { fprintf(stderr, "%s:%d: CHECK failed: %s\n", \
        __FILE__, __LINE__, #x); abort(); } } while (0)

#define NFRAMES 256
#define DEAD_ID 7
#define PEER_ID 9

struct shared {
        struct rte_mbuf frame[NFRAMES];
        unsigned returned[NFRAMES];
        struct onvm_nf nf;              /* the NF under test */
        int stop_point;                 /* XPM_TEST_POINT to stop at */
        int stop_hit;                   /* stop at this hit of that point */
        int hits;
        int stop_in_free;               /* legacy control: stop inside free */
        unsigned char ring_mem[] __rte_cache_aligned;
};

static struct shared *sh;

static void test_point(int n);
static void test_free(struct rte_mbuf *m);
#define XPM_TEST_POINT(n) test_point(n)
#define XPM_DROP_BUF_SIZE 32 /* small, so buffer-full paths run */
#define rte_pktmbuf_free test_free
#include "onvm_pkt_common.c"
#undef rte_pktmbuf_free

/* Symbols onvm_pkt_common.c refers to on paths this test never takes. */
struct onvm_nf *nfs;
struct port_info *ports;
struct onvm_service_chain *default_chain;
static uint16_t next_service;
static unsigned lookup_calls;
uint16_t onvm_sc_service_to_nf_map(uint16_t s, struct rte_mbuf *p) { (void)p; return s == next_service ? s : 0; }
int onvm_flow_dir_get_pkt(struct rte_mbuf *p, struct onvm_flow_entry **e) { (void)p; (void)e; lookup_calls++; return -1; }

static void
test_point(int n) {
        if (sh->stop_point == n && ++sh->hits == sh->stop_hit)
                raise(SIGSTOP);
}

static void
test_free(struct rte_mbuf *m) {
        long i = m - sh->frame;
        CHECK(i >= 0 && i < NFRAMES);
        if (sh->stop_in_free)
                raise(SIGSTOP);
        __atomic_add_fetch(&sh->returned[i], 1, __ATOMIC_SEQ_CST);
}

static uint8_t
owner(int i) {
        return onvm_get_pkt_meta(&sh->frame[i])->owner;
}

static void
set_owner(int i, uint8_t id) {
        onvm_get_pkt_meta(&sh->frame[i])->owner = id;
}

/* The manager's tx_q consumer for action DROP (onvm_combined_control.c). */
static unsigned
manager_consume(struct rte_ring *r) {
        struct rte_mbuf *m;
        unsigned n = 0;
        while (rte_ring_dequeue(r, (void **)&m) == 0) {
                CHECK(onvm_get_pkt_meta(m)->action == ONVM_NF_ACTION_DROP);
                onvm_get_pkt_meta(m)->owner = 0;
                test_free(m);
                n++;
        }
        return n;
}

/* stop_nf(): drain the dead NF's rings, then sweep frames still tagged with
 * it that are on no ring (the drained ring is empty, so nothing is marked). */
static void
manager_recover(struct rte_ring *r, uint8_t dead) {
        uint8_t queued[NFRAMES] = { 0 };
        uint32_t tail = r->cons.tail, head = r->prod.tail;
        const void *const *slots = (const void *const *)&r[1];

        for (uint32_t i = tail; i != head; i++)
                queued[(struct rte_mbuf *)slots[i & r->mask] - sh->frame] = 1;
        (void)manager_consume(r);
        for (int i = 0; i < NFRAMES; i++) {
                if (owner(i) != dead || queued[i])
                        continue;
                set_owner(i, 0);
                test_free(&sh->frame[i]);
        }
}

static struct rte_ring *
reset(unsigned ring_count, int held_first, int held_n) {
        struct rte_ring *r = (struct rte_ring *)sh->ring_mem;
        memset(sh->frame, 0, sizeof(sh->frame));
        memset(sh->returned, 0, sizeof(sh->returned));
        for (int i = 0; i < NFRAMES; i++) {
                rte_pktmbuf_reset(&sh->frame[i]);
                set_owner(i, 0);
        }
        for (int i = held_first; i < held_first + held_n; i++)
                set_owner(i, DEAD_ID);
        /* A live peer's frames: recovery of DEAD_ID must not touch them. */
        for (int i = NFRAMES - 16; i < NFRAMES; i++)
                set_owner(i, PEER_ID);
        CHECK(rte_ring_init(r, "tx_q", ring_count, RING_F_SP_ENQ | RING_F_SC_DEQ) == 0);
        memset(&sh->nf, 0, sizeof(sh->nf));
        sh->nf.instance_id = DEAD_ID;
        sh->nf.tx_q = r;
        sh->stop_point = sh->stop_hit = sh->hits = sh->stop_in_free = 0;
        return r;
}

/* NF child: drop held frames one by one, flushing every flush_every drops. */
static void
nf_child(int deferred, int first, int n, int flush_every) {
        onvm_pkt_set_deferred_drop(deferred);
        memset(xpm_drop_bufs, 0, sizeof(xpm_drop_bufs));
        for (int i = 0; i < n; i++) {
                CHECK(onvm_pkt_drop_from_nf(&sh->frame[first + i], &sh->nf) == 1);
                if (flush_every && (i + 1) % flush_every == 0)
                        onvm_pkt_flush_drops(&sh->nf);
        }
        onvm_pkt_flush_drops(&sh->nf);
        _exit(0);
}

static int
check(const char *name, int first, int n, int expect_leak) {
        int ok = 1, leaked = 0, doubled = 0, touched = 0;
        for (int i = 0; i < NFRAMES; i++) {
                int held = i >= first && i < first + n;
                if (held && sh->returned[i] == 0) leaked++;
                if (sh->returned[i] > 1) doubled++;
                if (!held && sh->returned[i] != 0) touched++;
        }
        for (int i = NFRAMES - 16; i < NFRAMES; i++)
                if (owner(i) != PEER_ID) touched++;
        ok = expect_leak ? (leaked > 0 && doubled == 0 && touched == 0)
                         : (leaked == 0 && doubled == 0 && touched == 0);
        printf("%-48s held=%3d leaked=%d doubled=%d other_touched=%d %s\n", name, n,
               leaked, doubled, touched, ok ? "PASS" : "FAIL");
        return ok;
}

/* Run the child to a stop point (or to completion), SIGKILL it there, then
 * recover. If consume_first, the manager consumed the tx_q while the NF ran. */
static int
run_stop_case(const char *name, int deferred, unsigned ring_count, int n,
              int flush_every, int point, int hit, int in_free, int expect_leak) {
        int status;
        struct rte_ring *r = reset(ring_count, 0, n);
        pid_t c;

        sh->stop_point = point;
        sh->stop_hit = hit;
        sh->stop_in_free = in_free;
        c = fork();
        CHECK(c >= 0);
        if (c == 0)
                nf_child(deferred, 0, n, flush_every);
        CHECK(waitpid(c, &status, WUNTRACED) == c);
        if (WIFSTOPPED(status)) {
                CHECK(kill(c, SIGKILL) == 0);
                CHECK(waitpid(c, &status, 0) == c);
        } else {
                CHECK(WIFEXITED(status) && WEXITSTATUS(status) == 0);
        }
        sh->stop_in_free = 0;
        if (getenv("XPM_DEBUG"))
                fprintf(stderr, "dbg: status=%#x ring=%u owner0=%u action0=%u ret0=%u\n", status,
                        rte_ring_count(r), owner(0), onvm_get_pkt_meta(&sh->frame[0])->action, sh->returned[0]);
        manager_recover(r, DEAD_ID);
        return check(name, 0, n, expect_leak);
}

static void
request_shutdown(int signal_number) {
        (void)signal_number;
        onvm_pkt_stop_deferred_drop_wait();
}

/* Fill the TX ring and private buffer, then interleave either a manager
 * drain or SIGTERM with the first forced flush that makes no progress. */
static int
run_backpressure(int shutdown) {
        const unsigned queued = 15;
        const int n = queued + XPM_DROP_BUF_SIZE + 1;
        int status;
        struct rte_ring *r = reset(16, 0, n);

        sh->stop_point = 3;
        sh->stop_hit = 2; /* initial publication, then forced full-ring flush */
        pid_t c = fork();
        CHECK(c >= 0);
        if (c == 0) {
                CHECK(signal(SIGTERM, request_shutdown) != SIG_ERR);
                alarm(5);
                onvm_pkt_set_deferred_drop(1);
                for (unsigned i = 0; i < queued; i++)
                        CHECK(onvm_pkt_drop_from_nf(&sh->frame[i], &sh->nf) == 1);
                onvm_pkt_flush_drops(&sh->nf);
                for (unsigned i = queued; i < (unsigned)n; i++)
                        CHECK(onvm_pkt_drop_from_nf(&sh->frame[i], &sh->nf) == 1);
                CHECK(xpm_drop_bufs[DEAD_ID].count == XPM_DROP_BUF_SIZE);
                _exit(0);
        }
        CHECK(waitpid(c, &status, WUNTRACED) == c && WIFSTOPPED(status));
        CHECK(rte_ring_full(r));
        CHECK(owner(n - 1) == DEAD_ID && sh->returned[n - 1] == 0);
        if (shutdown)
                CHECK(kill(c, SIGTERM) == 0);
        else {
                struct rte_mbuf *pkt;
                CHECK(rte_ring_dequeue(r, (void **)&pkt) == 0);
                onvm_get_pkt_meta(pkt)->owner = 0;
                test_free(pkt);
        }
        CHECK(kill(c, SIGCONT) == 0);
        CHECK(waitpid(c, &status, 0) == c && WIFEXITED(status) && WEXITSTATUS(status) == 0);
        CHECK(rte_ring_count(r) == queued);
        manager_recover(r, DEAD_ID);
        return check(shutdown ? "deferred: SIGTERM during full-buffer wait"
                              : "deferred: manager drain releases full-buffer wait", 0, n, 0);
}

static int
run_drop_accounting(void) {
        struct rte_ring *r = reset(2, 0, 2);
        struct queue_mgr tx_mgr = {0};
        struct rte_mbuf *policy[] = { &sh->frame[0] };
        struct packet_buf failed = { .count = 1, .buffer = { &sh->frame[1] } };

        onvm_pkt_set_deferred_drop(1);
        onvm_get_pkt_meta(policy[0])->action = ONVM_NF_ACTION_DROP;
        onvm_get_pkt_meta(failed.buffer[0])->action = ONVM_NF_ACTION_OUT;
        onvm_pkt_process_tx_batch(&tx_mgr, policy, 1, &sh->nf);
        onvm_pkt_flush_drops(&sh->nf);
        CHECK(rte_ring_full(r));
        onvm_pkt_enqueue_tx_thread(&failed, &sh->nf);
        CHECK(sh->nf.stats.act_drop == 1 && sh->nf.stats.tx_drop == 1 && sh->nf.stats.tx == 0);
        CHECK(failed.count == 0 && owner(1) == DEAD_ID);
        CHECK(manager_consume(r) == 1);
        onvm_pkt_flush_drops(&sh->nf);
        CHECK(manager_consume(r) == 1);
        CHECK(sh->nf.stats.act_drop == 1 && sh->nf.stats.tx_drop == 1);
        return check("deferred: policy vs TX enqueue drop counters", 0, 2, 0);
}

static void
run_next_default_chain(void) {
        struct onvm_service_chain chain = { .chain_length = 3 };
        struct onvm_nf destinations[4] = {0};
        struct packet_buf buffers[4] = {0};
        struct queue_mgr tx_mgr = { .nf_rx_bufs = buffers };
        struct rte_mbuf *packet[] = { &sh->frame[0] };
        struct onvm_pkt_meta *meta = onvm_get_pkt_meta(packet[0]);

        reset(64, 0, 1);
        default_chain = &chain;
        nfs = destinations;
        chain.sc[2].action = ONVM_NF_ACTION_TONF;
        chain.sc[2].destination = 2;
        chain.sc[3].action = ONVM_NF_ACTION_TONF;
        chain.sc[3].destination = 3;
        destinations[2].status = NF_RUNNING;
        destinations[3].status = NF_RUNNING;
        onvm_pkt_set_deferred_drop(1);
        lookup_calls = 0;
        meta->chain_index = 1;
        meta->action = ONVM_NF_ACTION_NEXT;
        next_service = 2;
        onvm_pkt_process_tx_batch(&tx_mgr, packet, 1, &sh->nf);
        CHECK(meta->chain_index == 2 && meta->destination == 2);
        CHECK(buffers[2].count == 1 && buffers[2].buffer[0] == packet[0]);
        buffers[2].count = 0;
        meta->action = ONVM_NF_ACTION_NEXT;
        next_service = 3;
        onvm_pkt_process_tx_batch(&tx_mgr, packet, 1, &destinations[2]);
        CHECK(meta->chain_index == 3 && meta->destination == 3);
        CHECK(buffers[3].count == 1 && buffers[3].buffer[0] == packet[0]);
        CHECK(lookup_calls == 0);
        next_service = 0;
        default_chain = NULL;
        nfs = NULL;
        printf("NEXT: two default-chain advances without SDN lookup PASS\n");
}

/* Randomized: the manager consumes concurrently; SIGKILL at a random time. */
static int
run_random(unsigned iters, unsigned seed) {
        unsigned fails = 0, killed_mid = 0;
        srand(seed);
        for (unsigned it = 0; it < iters; it++) {
                int n = 32 + rand() % 160, status;
                struct rte_ring *r = reset(64, 0, n);
                pid_t c = fork();
                struct timespec t0, now;
                long budget_ns = rand() % 200000;

                CHECK(c >= 0);
                if (c == 0)
                        nf_child(1, 0, n, 1 + rand() % 16);
                clock_gettime(CLOCK_MONOTONIC, &t0);
                for (;;) {
                        manager_consume(r);
                        clock_gettime(CLOCK_MONOTONIC, &now);
                        if ((now.tv_sec - t0.tv_sec) * 1000000000L + now.tv_nsec - t0.tv_nsec > budget_ns)
                                break;
                }
                kill(c, SIGKILL);
                CHECK(waitpid(c, &status, 0) == c);
                if (WIFSIGNALED(status))
                        killed_mid++;
                manager_recover(r, DEAD_ID);
                for (int i = 0; i < NFRAMES; i++) {
                        unsigned want = i < n ? 1u : 0u;
                        if (sh->returned[i] != want) { fails++; break; }
                }
        }
        printf("%-48s iterations=%u killed_mid_run=%u failures=%u %s\n",
               "random SIGKILL with concurrent manager", iters, killed_mid, fails,
               fails ? "FAIL" : "PASS");
        return fails == 0;
}

/* Restart: after recovery a new instance drops the returned frames again. */
static int
run_restart(void) {
        int ok = run_stop_case("restart: first instance killed mid-flush", 1, 64, 100, 8, 3, 4, 0, 0);
        int status;
        struct rte_ring *r = (struct rte_ring *)sh->ring_mem;
        pid_t c;

        CHECK(rte_ring_init(r, "tx_q2", 64, RING_F_SP_ENQ | RING_F_SC_DEQ) == 0);
        memset(sh->returned, 0, sizeof(sh->returned));
        for (int i = 0; i < 100; i++)
                set_owner(i, 8);
        sh->nf.instance_id = 8;
        sh->stop_point = 0;
        c = fork();
        CHECK(c >= 0);
        if (c == 0)
                nf_child(1, 0, 100, 8);
        while (waitpid(c, &status, WNOHANG) == 0)
                manager_consume(r);
        manager_recover(r, 8);
        return check("restart: new instance drops the same frames", 0, 100, 0) && ok;
}

int
main(int argc, char **argv) {
        int ok = 1, n;
        unsigned iters = argc > 1 && strcmp(argv[argc - 1], "--") ? (unsigned)atoi(argv[argc - 1]) : 2000;
        size_t ring_bytes = rte_ring_get_memsize(1024);

        n = rte_eal_init(argc, argv);
        CHECK(n >= 0);
        sh = mmap(NULL, sizeof(*sh) + ring_bytes, PROT_READ | PROT_WRITE,
                  MAP_SHARED | MAP_ANONYMOUS, -1, 0);
        CHECK(sh != MAP_FAILED);

        /* Control: the old order (clear tag, then free) leaks at this point. */
        ok &= run_stop_case("legacy: SIGKILL between tag clear and free", 0, 64, 1, 0, 0, 0, 1, 1);
        /* Deferred drop: every point of the path. */
        ok &= run_stop_case("deferred: killed after the first drop is buffered", 1, 64, 40, 0, 1, 1, 0, 0);
        ok &= run_stop_case("deferred: killed with all drops buffered", 1, 64, 30, 0, 1, 30, 0, 0);
        ok &= run_stop_case("deferred: killed before tx_q enqueue", 1, 64, 40, 0, 2, 1, 0, 0);
        ok &= run_stop_case("deferred: killed after enqueue, before compaction", 1, 64, 40, 0, 3, 1, 0, 0);
        ok &= run_stop_case("deferred: killed mid-run, periodic flushes", 1, 64, 100, 8, 3, 6, 0, 0);
        ok &= run_stop_case("deferred: tx_q full, remainder held privately", 1, 16, 40, 0, 3, 1, 0, 0);
        ok &= run_stop_case("deferred: buffer full forces flush, killed after", 1, 1024, 100, 0, 3, 2, 0, 0);
        ok &= run_stop_case("deferred: buffer full forces flush, killed before", 1, 1024, 100, 0, 2, 3, 0, 0);
        ok &= run_stop_case("deferred: completed, then NF dies", 1, 1024, 200, 8, 0, 0, 0, 0);
        ok &= run_backpressure(0);
        ok &= run_backpressure(1);
        ok &= run_drop_accounting();
        run_next_default_chain();
        ok &= run_restart();
        ok &= run_random(iters, 12345);
        printf(ok ? "ALL PASS\n" : "SOME FAILED\n");
        return ok ? 0 : 1;
}
