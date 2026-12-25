/* SPDX-License-Identifier: BSD-3-Clause */
#include <assert.h>
#include <errno.h>
#include <stdint.h>
#include <string.h>
#include "onvm_common.h"
#include "onvm_sc_common.h"

struct guarded_chain {
        uint64_t before;
        struct onvm_service_chain chain;
        uint64_t after;
};

int main(void) {
        _Static_assert(ONVM_MAX_CHAIN_LENGTH >= 8, "eight NF stages required");
        _Static_assert(sizeof(((struct onvm_service_chain *)0)->sc) /
                       sizeof(struct onvm_service_chain_entry) > ONVM_MAX_CHAIN_LENGTH,
                       "one-based service-chain indexes need a reserved zero slot");
        for (unsigned length = 1; length <= 8; length++) {
                struct guarded_chain value;
                memset(&value, 0, sizeof(value));
                value.before = UINT64_C(0x123456789abcdef0);
                value.after = UINT64_C(0xfedcba9876543210);
                value.chain.ref_cnt = 1;
                value.chain.sc[0].destination = UINT16_MAX;
                for (unsigned stage = 1; stage <= length; stage++) {
                        assert(onvm_sc_append_entry(&value.chain, ONVM_NF_ACTION_TONF, stage) == 0);
                }
                assert(value.chain.chain_length == length);
                assert(value.chain.ref_cnt == 1);
                assert(value.chain.sc[0].destination == UINT16_MAX);
                assert(value.before == UINT64_C(0x123456789abcdef0));
                assert(value.after == UINT64_C(0xfedcba9876543210));
                for (unsigned stage = 1; stage <= length; stage++) {
                        assert(value.chain.sc[stage].destination == stage);
                        assert(value.chain.sc[stage].action == ONVM_NF_ACTION_TONF);
                }
                if (length == ONVM_MAX_CHAIN_LENGTH) {
                        uint8_t before[sizeof(value)];
                        memcpy(before, &value, sizeof(value));
                        assert(onvm_sc_append_entry(&value.chain, ONVM_NF_ACTION_TONF, 9) == ENOSPC);
                        assert(memcmp(before, &value, sizeof(value)) == 0);
                }
        }
        return 0;
}
