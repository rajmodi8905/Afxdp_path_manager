/* SPDX-License-Identifier: BSD-3-Clause
 *
 * Test-only XPM native NF type, registered through XPM's own registry API
 * (afxdp_nf_register_type), to show the adapter hosts any registered native
 * NF handler and passes it the holder XPM itself would: UMEM offset, length,
 * chain position. Compiled with XPM's headers, like a real native NF.
 */
#include "onvm_afxdp_nf_registry.h"

static uint64_t last_addr;
static uint32_t last_len;
static uint8_t last_chain_index;
static uint16_t last_nf_position;
static uint64_t calls;
static uint8_t forced_action = AFXDP_NF_ACTION_NEXT;
static int setups, teardowns;

static int
probe_handler(struct afxdp_pkt_holder *pkt, struct afxdp_nf *nf) {
        last_addr = pkt->desc.umem_addr;
        last_len = pkt->desc.len;
        last_chain_index = pkt->meta.chain_index;
        last_nf_position = nf->chain_position;
        calls++;
        pkt->meta.action = forced_action;
        return 0;
}

static int
probe_setup(struct afxdp_nf *nf) {
        (void)nf;
        setups++;
        return 0;
}

static void
probe_teardown(struct afxdp_nf *nf) {
        (void)nf;
        teardowns++;
}

int
test_probe_register(void) {
        return afxdp_nf_register_type("test_probe", probe_handler, probe_setup, probe_teardown);
}

void
test_probe_set_action(uint8_t action) {
        forced_action = action;
}

void
test_probe_last(uint64_t *addr, uint32_t *len, uint8_t *chain_index,
                uint16_t *position, uint64_t *count, int *setup_calls, int *teardown_calls) {
        *addr = last_addr;
        *len = last_len;
        *chain_index = last_chain_index;
        *position = last_nf_position;
        *count = calls;
        *setup_calls = setups;
        *teardown_calls = teardowns;
}
