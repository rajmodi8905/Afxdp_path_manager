# Combined-manager claim ledger

This ledger maps each paper-facing claim to code and required validation.
`implementation.md` remains the normative completion specification.  A claim
is supported only after its referenced Stage 9 server evidence exists under
`logs/`; compilation alone is not evidence.

| Claim | Code entry points | Validation |
|---|---|---|
| Two hardware-facing AF_XDP ports | `afxdp_init`, `afxdp_configure_socket` | Attached programs and per-port XSKMAP entries from `bpftool` |
| One registered, shared UMEM | `afxdp_configure_umem`, `xsk_socket__create_shared` call in `afxdp_configure_socket` | syscall trace plus startup lifecycle log |
| Static 50/50 slice ownership | frame allocator in `onvm_afxdp.c` | allocator negative tests and stable idle pool totals |
| Native userspace zero-copy | endpoint-direct one-NF route in `afxdp_handle_receive`, `afxdp_process_endpoint_nf`, and `afxdp_submit_egress`; inter-NF ring setup in `afxdp_chain_init` | original UMEM address carried by `afxdp_pkt_holder`, no native copy primitive, explicit kernel zero-copy option, validation overload and exact RX/NF/TX counts in `native-endpoint-direct-*-20260920-capacity` |
| AF_XDP endpoints are not DPDK queues | Port 0 RX/Fill and TX/Completion access in `onvm_afxdp.c`; one-NF transport-ring suppression in `afxdp_chain_init` | startup topology lines report no NF transport rings and worker map reports `native-TX=0 native-NF=0` |
| Standard ONVM mbuf compatibility | combined control plane and `onvm_combined_dpdk.c` | unmodified secondary NFs register READY and receive standard metadata |
| Exactly two compatibility copies | `combined_dpdk_rx`, `combined_dpdk_tx` | per-port copy counters and translation unit tests |
| Same-port L2 reflection without e-switch recirculation | final native and compatibility egress paths swap Ethernet source/destination once | helper unit test plus physical/vport NIC counters in the simultaneous traffic gate |
| Independent chain lifecycle | native chain plus ONVM control worker | readiness, NF restart, shutdown and immediate manager restart |
| Busy and event-driven operation | AF_XDP and manager worker loops | thread states/CPU accounting in both profile runs |
| Diagnosable ownership and drops | per-port/NF/pool statistics | stable zero counters during no-traffic gate and fault injection |
| No runtime cross-chain handoff | deliberately no entry point | forbidden-path/static review; claim report marks it out of scope |

The combined binary must also pass `scripts/check_combined_forbidden_paths.sh`,
which rejects DPDK Ethernet burst calls and DPDK AF_XDP PMD configuration in
the combined sources.

The current host topology uses `enp129s0f0np0` and `enp129s0f1np1` as the
NUMA-3 DUT ports. Independent simultaneous traffic is sourced from their
physical peers `enp193s0f0np0` and `enp193s0f1np1` on NUMA node 2. This is
still external NIC traffic, not a runtime cross-chain handoff.
