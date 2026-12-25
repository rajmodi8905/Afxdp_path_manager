/* SPDX-License-Identifier: BSD-3-Clause */
/* Userspace stand-in for <bpf/bpf_helpers.h>: lets tests/p5_units/xdp_policy.c
 * compile af_xdp_kern.c as ordinary C and drive its decision logic. */
#ifndef P5_MOCK_BPF_HELPERS_H
#define P5_MOCK_BPF_HELPERS_H
#define SEC(name)
#define __uint(name, val) int (*name)[val]
#define __type(name, val) __typeof__(val) *name
#ifndef __always_inline
#define __always_inline inline __attribute__((always_inline))
#endif
static void *bpf_map_lookup_elem(void *map, const void *key);
static long bpf_redirect_map(void *map, unsigned long long key, unsigned long long flags);
#endif
