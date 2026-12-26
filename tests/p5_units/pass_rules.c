/* SPDX-License-Identifier: BSD-3-Clause */
/* Unit tests for the E4 XDP pass-rule parser (no BPF, no NIC). */
#include <assert.h>
#include <stdio.h>

#include "onvm_afxdp_pass_rules.h"

int
main(void) {
        struct afxdp_pass_rule rules[AFXDP_PASS_RULES_MAX];

        assert(afxdp_parse_pass_rules(NULL, rules, AFXDP_PASS_RULES_MAX) == 0);
        assert(afxdp_parse_pass_rules("", rules, AFXDP_PASS_RULES_MAX) == 0);

        assert(afxdp_parse_pass_rules("tcp:5201", rules, AFXDP_PASS_RULES_MAX) == 1);
        assert(rules[0].proto == AFXDP_PASS_PROTO_TCP && rules[0].port == 5201);

        assert(afxdp_parse_pass_rules("tcp:5201,udp:5001,tcp:1", rules,
                                      AFXDP_PASS_RULES_MAX) == 3);
        assert(rules[1].proto == AFXDP_PASS_PROTO_UDP && rules[1].port == 5001);
        assert(rules[2].proto == AFXDP_PASS_PROTO_TCP && rules[2].port == 1);
        assert(afxdp_parse_pass_rules("udp:65535", rules, AFXDP_PASS_RULES_MAX) == 1);
        /* The same port under both protocols is two distinct rules. */
        assert(afxdp_parse_pass_rules("tcp:80,udp:80", rules, AFXDP_PASS_RULES_MAX) == 2);

        static const char *const invalid[] = {
                "tcp", "tcp:", ":5201", "tcp:0", "tcp:65536", "tcp:123456",
                "sctp:5201", "TCP:5201", "tcp:52a1", "tcp:-1", "tcp:+1",
                "tcp: 5201", "tcp:5201,", ",tcp:5201", "tcp:5201,,udp:1",
                "tcp:5201,tcp:5201", "tcp:5201;udp:1", "tcp5201", "tc:1",
        };
        for (size_t i = 0; i < sizeof(invalid) / sizeof(invalid[0]); i++) {
                if (afxdp_parse_pass_rules(invalid[i], rules, AFXDP_PASS_RULES_MAX) != -EINVAL) {
                        fprintf(stderr, "accepted invalid rule spec '%s'\n", invalid[i]);
                        return 1;
                }
        }
        /* Capacity limit. */
        assert(afxdp_parse_pass_rules("tcp:1,tcp:2,tcp:3", rules, 2) == -EINVAL);
        assert(afxdp_parse_pass_rules("tcp:1,tcp:2", rules, 2) == 2);
        assert(afxdp_parse_pass_rules("tcp:1", NULL, 2) == -EINVAL);
        puts("XDP pass-rule parser tests: PASS");
        return 0;
}
