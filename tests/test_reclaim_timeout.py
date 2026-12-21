"""Exercise the recovery control flow without a DPDK process or NIC."""

from pathlib import Path
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
CONTROL = ROOT / 'onvm/onvm_mgr/afxdp/onvm_combined_control.c'


class ReclaimTimeoutTest(unittest.TestCase):
    def test_ring_storage_survives_until_producers_are_quiescent(self):
        source = CONTROL.read_text()
        start = source.index('static void\nstop_nf(')
        end = source.index('\nstatic int\nstart_nf(', start)
        reclaim = source[start:end]
        with tempfile.TemporaryDirectory() as temp:
            test = Path(temp) / 'check.c'
            binary = Path(temp) / 'check'
            test.write_text(PREAMBLE + reclaim + TEST)
            subprocess.run(['cc', '-std=c11', '-Wall', '-Wextra', '-Werror',
                            str(test), '-o', str(binary)], check=True)
            subprocess.run([str(binary)], check=True)


PREAMBLE = r"""
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <string.h>

enum { NF_RUNNING = 1, NF_STARTING, NF_STOPPED, MAX_NFS = 4 };
struct onvm_nf {
        uint8_t status;
        uint16_t service_id, instance_id;
        void *rx_q, *tx_q, *msg_q, *tag;
};
struct onvm_nf_reclaim_slot { int armed; };
struct reclaim_state { struct onvm_nf_reclaim_slot slot[MAX_NFS]; };
struct combined_onvm_control { struct reclaim_state *reclaim; unsigned running; bool retired_clean[MAX_NFS]; };

static bool grace_passes, park_passes;
static unsigned drained, freed, resumed, swept, park_attempts, frees_at_resume;
#define supervision_clock_ns() 0
static void supervision_event(const char *event, ...) { (void)event; }
static void remove_service_instance(struct combined_onvm_control *ctl, uint16_t service, uint16_t id) {
        (void)ctl;
        (void)service;
        (void)id;
}
#define reclaim_untagged_burst(...) 0
#define rte_free(ring) rte_ring_free(ring)

static bool wait_datapath_quiescent(struct combined_onvm_control *ctl) {
        (void)ctl;
        return grace_passes;
}
static bool park_other_nfs(struct combined_onvm_control *ctl, uint16_t id, uint32_t *gen) {
        (void)ctl;
        (void)id;
        park_attempts++;
        *gen = 1;
        return park_passes;
}
static void resume_nfs(struct combined_onvm_control *ctl, uint32_t gen) {
        (void)ctl;
        assert(gen == 1);
        frees_at_resume = freed;
        resumed++;
}
static unsigned drain_packet_ring(void *ring) {
        if (ring)
                drained++;
        return ring != NULL;
}
static unsigned sweep_owned_frames(struct combined_onvm_control *ctl, uint16_t id, unsigned *refused) {
        (void)ctl;
        (void)id;
        *refused = 0;
        swept++;
        return 1;
}
static void rte_ring_free(void *ring) {
        assert(ring);
        freed++;
}
"""


TEST = r"""
int main(void) {
        int rx, tx, msg;
        struct reclaim_state state = {.slot = {{0}, {1}}};
        struct combined_onvm_control ctl = { .reclaim = &state, .running = 1 };
        struct onvm_nf saved = {
                .status = NF_RUNNING, .service_id = 1, .instance_id = 1,
                .rx_q = &rx, .tx_q = &tx, .msg_q = &msg
        };
        struct onvm_nf failed = saved;
        stop_nf(&ctl, &failed, "exit_detected");
        assert(failed.status == NF_STOPPED && failed.rx_q == &rx);
        assert(!park_attempts && !drained && !freed && !swept);
        /* Retained rings keep the ID out of the reuse pool. */
        assert(!ctl.retired_clean[1]);
        stop_nf(&ctl, &failed, "shutdown");
        assert(!failed.rx_q && drained == 2 && freed == 3 && swept == 1);
        assert(ctl.retired_clean[1]);
        ctl.retired_clean[1] = false;

        grace_passes = true;
        failed = saved;
        state.slot[1].armed = 1;
        stop_nf(&ctl, &failed, "exit_detected");
        assert(failed.status == NF_STOPPED && failed.rx_q == &rx);
        assert(park_attempts == 1 && resumed == 1 && frees_at_resume == 3);
        assert(drained == 2 && freed == 3 && swept == 1);
        assert(!ctl.retired_clean[1]);
        stop_nf(&ctl, &failed, "shutdown");
        assert(!failed.rx_q && drained == 4 && freed == 6 && swept == 2);

        park_passes = true;
        failed = saved;
        state.slot[1].armed = 1;
        stop_nf(&ctl, &failed, "exit_detected");
        assert(!failed.rx_q && failed.status == NF_STOPPED);
        assert(park_attempts == 2 && resumed == 2 && frees_at_resume == 9);
        assert(drained == 6 && freed == 9 && swept == 3);
        assert(ctl.retired_clean[1]);
        return 0;
}
"""

if __name__ == '__main__':
    unittest.main()
