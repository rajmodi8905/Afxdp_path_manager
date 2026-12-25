/* SPDX-License-Identifier: BSD-3-Clause */
/*
 * XDP pass-through rules for ordinary Linux traffic (deployment experiment E4).
 *
 * af_xdp_kern.c always passes ARP and IPv4 TCP port 22 to the kernel. A
 * manager started with AFXDP_XDP_PASS="tcp:5201,udp:5001" additionally passes
 * IPv4 TCP/UDP frames whose source or destination port matches one rule.
 * The manager writes the rules into the program's xpm_pass_ports hash map and
 * the rule count into xpm_pass_config[0] before any socket is bound; with the
 * variable unset or empty the map stays empty and the count stays zero, so the
 * program's behaviour is byte-for-byte the historical one.
 *
 * Header-only and libc-only so tests/afxdp_helpers can check the parser.
 */
#ifndef _ONVM_AFXDP_PASS_RULES_H_
#define _ONVM_AFXDP_PASS_RULES_H_

#include <errno.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

#define AFXDP_PASS_RULES_MAX 32
#define AFXDP_PASS_PROTO_TCP 6
#define AFXDP_PASS_PROTO_UDP 17

/* Key layout shared with struct xpm_pass_key in af_xdp_kern.c. The port is
 * kept in host order here; the loader stores htons(port) in the map key. */
struct afxdp_pass_rule {
        uint8_t proto;
        uint16_t port;
};

/*
 * Parse "proto:port[,proto:port...]" with proto tcp or udp and port 1..65535.
 * Returns the number of rules (0 for NULL or ""), or -EINVAL for any
 * malformed, duplicate or excess entry; on error *rules is left unspecified.
 */
static inline int
afxdp_parse_pass_rules(const char *spec, struct afxdp_pass_rule *rules,
                       int max_rules) {
        int count = 0;
        const char *item = spec;

        if (!spec || !*spec)
                return 0;
        if (!rules || max_rules <= 0)
                return -EINVAL;
        for (;;) {
                uint8_t proto;
                const char *colon = strchr(item, ':');
                const char *stop = strchr(item, ',');
                char digits[8];
                size_t length;
                char *end = NULL;
                unsigned long port;

                if (!stop)
                        stop = item + strlen(item);
                if (!colon || colon > stop)
                        return -EINVAL;
                if (colon - item == 3 && strncmp(item, "tcp", 3) == 0)
                        proto = AFXDP_PASS_PROTO_TCP;
                else if (colon - item == 3 && strncmp(item, "udp", 3) == 0)
                        proto = AFXDP_PASS_PROTO_UDP;
                else
                        return -EINVAL;
                length = (size_t)(stop - colon - 1);
                if (length < 1 || length > 5)
                        return -EINVAL;
                memcpy(digits, colon + 1, length);
                digits[length] = '\0';
                for (size_t i = 0; i < length; i++)
                        if (digits[i] < '0' || digits[i] > '9')
                                return -EINVAL;
                port = strtoul(digits, &end, 10);
                if (!end || *end || port < 1 || port > 65535)
                        return -EINVAL;
                for (int i = 0; i < count; i++)
                        if (rules[i].proto == proto && rules[i].port == port)
                                return -EINVAL;
                if (count >= max_rules)
                        return -EINVAL;
                rules[count].proto = proto;
                rules[count].port = (uint16_t)port;
                count++;
                if (!*stop)
                        return count;
                item = stop + 1;
        }
}

#endif /* _ONVM_AFXDP_PASS_RULES_H_ */
